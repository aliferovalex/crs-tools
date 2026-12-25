"""Bind a stored lifecycle CF to source snapshots and shared packet graph rules."""
from crs_tools.storage.frozen_inputs import frozen_bytes
import base64,copy,re,uuid
from pathlib import Path

from crs_tools.build import partial_artifact
from crs_tools.changes import bootstrap_context
from crs_tools.changes import compiled_creation
from crs_tools.changes import compiled_dependencies
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.changes import compiled_metadata
from crs_tools.formats import cf_records
from crs_tools.changes import common_attribute_context
from crs_tools.changes import bootstrap_ancestors
from crs_tools.exports import configuration_export as export
from crs_tools.repository import external_data
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_targets
from crs_tools.metadata import native_configuration_reader
from crs_tools.changes import native_owner_paths
from crs_tools.changes import partial_command_interfaces
from crs_tools.changes import partial_exchange_content
from crs_tools.changes import partial_role_rights
from crs_tools.changes import partial_subsystem_content
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_references
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.changes import packet_builder as packets
from crs_tools.exports import partial_baseline as partial
from crs_tools.build import partial_records as compilation
from crs_tools.changes import partial_dependencies
from crs_tools.changes import partial_structure, partial_resource_files
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits as limits
from crs_tools.repository import repository_metadata
from crs_tools.changes import partial_form_files
from crs_tools.exports import partial_vendor_support
from crs_tools.changes import serialization_context as contexts
from crs_tools.metadata import native_collections, native_external_functions
from crs_tools.changes import external_form_creation
from crs_tools.changes import external_native_donor
from crs_tools.changes import opaque_root_removals
from crs_tools.changes import root_registration_edits
from crs_tools.changes import object_resources
from crs_tools.changes import opaque_help
from crs_tools.changes import opaque_indexes
from crs_tools.exports import projected_index_export
from crs_tools.changes import predefined_rebinding
from crs_tools.repository import metadata_context
from crs_tools.changes import standalone_exchange


def reviewed_structure(review,data,frozen,submitted,*,source=None):
    snapshot=partial.scan(submitted)
    proofs={name:{key:row[key] for key in ('bytes','sha256')} for name,row in review['submitted_files'].items()}
    if snapshot!=proofs:raise ValueError('Submitted stored lifecycle files changed')
    # Regenerate inherited XML from the frozen source. Discovery must prove
    # the same branch IDs, input paths, owners and hashes again.
    branches=set(review.get('frozen_branch_ids',()))
    derived={name for name,key in review.get('carried_exports',{}).items()
             if data['entries'].get(key,{}).get('owner_id') in branches}
    derived.update(review.get('inherited_relocation_files',()))
    if projected:=review.get('projected_command_interfaces'):
        interfaces=dict(partial_command_interfaces.interface_routes(data,data['files'].keys()))
        renamed=review.get('renamed_paths',{})
        for key,path in projected.items():
            route=interfaces.get(key)
            if route is None or path!=renamed.get(route['path'],route['path']) or path not in snapshot:
                raise ValueError('Invalid projected command interface in the review')
            derived.add(path)
    if not derived<=snapshot.keys():raise ValueError('Invalid inherited branch file in the review')
    for path in derived:del snapshot[path]
    root_file=root_registration_edits.PLAN_FILE;root_edit=None
    if root_file in snapshot:
        if source is None:raise ValueError('Root collection plan requires its source CF')
        raw=frozen_bytes(submitted,root_file,snapshot.pop(root_file))
        root_edit=root_registration_edits.read(data,source,review['platform'],raw)
        if root_edit is None:raise ValueError('Reviewed native root plan no longer has changes')
    supplied_functions=review.get('supplied_external_functions',{})
    if not isinstance(supplied_functions,dict):
        raise ValueError('Invalid supplied external function proofs')
    options=dict(root_edit=root_edit,source=source,platform=review['platform'],
                 external_resource_donor=bool(supplied_functions or external_native_donor.reviewed_bodies(review)),
                 unprojected=compilation.unprojected_files(submitted.parent,review))
    result=partial_structure.discover_with_retargets(data,frozen,submitted,snapshot,**options)
    root_fields=('root_registrations','root_default_roles','root_default_language','root_properties','root_resource_removals','standalone_exchange','retained_root_resources','command_interface_context','subsystem_content_context','role_rights_context','carried_root_members','opaque_root_position_ids','opaque_root_streams','opaque_help_streams','opaque_form_modules',
                 'opaque_root_retargets','opaque_root_removal_ids','carried_collections','opaque_relocations','carried_exports','carried_help_targets','opaque_template_streams','empty_template_moves',
                 'frozen_branch_ids','inherited_relocation_files','branch_edits','branch_content_edits','opaque_index_streams',
                 'projected_command_interfaces','projected_reference_files',
                 'branch_content_retargets','stationary_content_retargets','stationary_type_retargets','form_type_retargets','form_path_retargets',
                 'resource_reference_retargets','subkonto_value_retargets','calculation_value_retargets',
                 'predefined_body_retargets','predefined_form_retargets','predefined_flowchart_retargets',
                 'native_subsystem_content_retargets','opaque_exchange_plan_content',
                 'exchange_plan_target_context','root_renames','module_removals','native_module_removal_routes',
                 'retire_resource_control','external_default_assignments','reoccupied_paths','replaced_paths')
    if (result is None or any(review.get(key)!=result['plan'].get(key) for key in root_fields)
            or any(review.get(key)!=value for key,value in result['plan'].items() if key!='kind')):
        raise ValueError('Stored lifecycle review differs from whole source/target declarations')
    lifecycle=result['plan'].get('resource_lifecycle')
    selected=set(review['object_ids'])-object_resources.opaque_resource_owners(result['plan'])
    supplied_bodies=external_native_donor.reviewed_bodies(review)
    bodies_by_path={}
    if supplied_bodies:
        from crs_tools.build.partial_structure_compilation import file_changes

        changed_files,_=file_changes(data,result['plan'])
        bodies_by_path=external_native_donor.stored_workspace_bodies(
            data,frozen,result,selected-set(review['new_ids']),changed_files)
        if supplied_bodies!=sorted(bodies_by_path):
            raise ValueError('Supplied external bodies differ from the stored lifecycle target files')
    created=review.get('created_external_branches',review.get('created_external_tables',{}))
    if not isinstance(created,dict) or (created and created!=external_native_donor.creations(
            data,result,supplied_owners=bodies_by_path)):
        raise ValueError('Created external table records differ from the stored lifecycle target files')
    branch_members=external_native_donor.creation_members(result['data']['objects'],result['files'],created,review['new_ids'])
    native_forms,_,_=external_native_donor.partial_existing_forms(data,frozen,result,bodies_by_path)
    kept_registrations=external_native_donor.stored_registration_owners(data,frozen,result,bodies_by_path)
    if sorted(kept_registrations)!=review.get('retained_external_registration_ids',[]):
        raise ValueError('Retained external registrations differ from the stored lifecycle target files')
    projected_owners=external_native_donor.stored_projected_owner_ids(data,frozen,result,
        selected-set(review['new_ids']))-bodies_by_path.keys()
    withheld=bodies_by_path.keys()|projected_owners|branch_members.keys()|set(created.values())|native_forms.keys()|kept_registrations.keys()
    compile_structure=external_native_donor.root_compilation_projection(data,frozen,result,created,branch_members)
    root=data['root_id']
    opaque_root_sources=external_native_donor.opaque_root_additions(data,created)
    if compile_structure is not result or opaque_root_sources:withheld.discard(root)
    _,retired_members=external_native_donor.branch_removals(data['objects'],set(review['removed_ids']),
        bodies_by_path.keys()|projected_owners)
    form_projection=external_form_creation.partial_plan(data,frozen,result,
        supplied_forms=branch_members.keys()|native_forms.keys(),supplied_removals=retired_members,
        projected_owners=projected_owners)
    form_context_owners=form_projection.keys()&projected_owners
    branch_help=external_native_donor.creation_help(result['data']['objects'],result['files'],branch_members)
    paths=external_native_donor.compilation_paths(result['data']['objects'],withheld-form_context_owners,help_routes=branch_help)
    selected.difference_update(withheld)
    exchange=result['plan'].get('standalone_exchange')
    command_context=result['plan'].get('command_interface_context')
    bodies=partial_structure.compilation_bodies(data,frozen,compile_structure,withheld=withheld)
    inputs=partial_structure.compilation_inputs(data,frozen,compile_structure,bodies,withheld=paths)
    preserved_classes=bootstrap_context.unchanged_classes(data,frozen,compile_structure,bodies)
    external_functions=partial_structure.external_function_context(data,frozen,compile_structure,bodies,source,review['platform'])
    supplied_members=result.get('supplied_function_members',{})
    if supplied_functions.keys()!=supplied_members.keys():
        raise ValueError('Supplied external functions differ from the stored lifecycle target files')
    for oid,members in supplied_members.items():
        proof=supplied_functions[oid]
        if (not isinstance(proof,dict) or proof.keys()!={'count','sha256'}
                or type(proof['count']) is not int or proof['count']!=len(members)
                or not isinstance(proof['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',proof['sha256'])):
            raise ValueError('Invalid supplied external function proof: '+oid)
        if oid not in branch_members and oid not in bodies_by_path:
            external_functions[oid]=dict(members=members,**proof)
    carried_collections={oid:rule for oid,rule in compile_structure['plan'].get('carried_collections',{}).items()
                         if oid not in withheld}
    root_streams=set(result['plan'].get('opaque_root_streams',()))
    resource_owner_routes=object_resources.compiler_resource_routes(result['plan'])
    index_routes=result['plan'].get('opaque_index_streams',{})
    exchange_targets=result['plan'].get('exchange_plan_target_context',{})
    context=None if resource_owner_routes or index_routes or exchange_targets else opaque_help.lifecycle_context(result['plan'],data['root_id'])
    if context is None:
        context_data,inputs,context_owners=opaque_help.reference_context(compile_structure['data'],inputs,source,review['platform'],
            result['plan'].get('opaque_help_streams',{}),managed_forms=result['plan'].get('opaque_form_modules',{}))
        context_data,inputs=native_owner_paths.compiler_resource_owners(context_data,inputs,source,review['platform'],resource_owner_routes)
        context_owners.update(row['owner_id'] for row in resource_owner_routes.values())
        rights_context=result['plan'].get('role_rights_context',{})
        context_data,inputs,native_targets=partial_role_rights.compiler_owner_context(
            context_data,inputs,source,review['platform'],rights_context,
            extra_targets=[*opaque_indexes.compiler_targets(index_routes),*partial_exchange_content.compiler_targets(exchange_targets)])
        context_owners.update(native_targets)
        if root_edit or root_streams:selected.discard(data['root_id'])
        owners=selected|context_owners if lifecycle or command_context or rights_context or resource_owner_routes or exchange_targets else context_owners or None
        if root_edit or root_streams:
            root_deletions=set(result['plan'].get('root_resource_removals',()))
            additions={key:route for key,route in (lifecycle or {}).get('new_streams',{}).items() if key in root_streams}
            _,context=root_registration_edits.context(context_data,frozen,bodies,inputs,source,review['platform'],
                root_registration_edits.compiler_registrations(result['plan'].get('root_registrations',{}),opaque_root_sources),
                preserve_classes=preserved_classes,
                owners=owners,
                streams=root_streams-root_deletions,added_streams=additions,carried_collections=carried_collections,
                project_subsystems=bool(command_context),external_functions=external_functions,
                default_roles=result['plan'].get('root_default_roles'))
        else:
            _,context=bootstrap_context.build_for_cf(context_data,frozen,bodies,inputs,source,review['platform'],
                preserve_classes=preserved_classes,owners=owners,carried_collections=carried_collections,
                project_subsystems=bool(exchange or command_context),external_functions=external_functions)
    declarations={key:value for key,value in review.get('compilation_context',{}).items()
                  if key not in ('native_collections','carried_collection_proof')}
    if context!=declarations:raise ValueError('Stored lifecycle compilation context changed')
    if result['plan'].get('resource_lifecycle',{}).get('source_streams') or 'unavailable_source_xml' in review or 'source_proof' in review:
        if source is None:raise ValueError('Unrepresented source proof requires the original CF')
        partial_resource_files.validate_source_proof(review,data,frozen,source,submitted.parent)
    return result


def record(data,oid,folder):
    row=data['objects'][oid];definition=row['definition']
    if definition is None:raise ValueError('Required stored lifecycle declaration is unavailable: '+oid)
    name=definition['path'];raw=frozen_bytes(folder,name,data['files'][name])
    node=partial.metadata_xml(raw,oid)
    return dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,parent_id=row['parent_id'],node=node,xml=raw.decode('utf-8-sig'))


def bind_branch_reference_records(ids,data,rows,state,removed,frozen,source,target,source_records,target_records,before,after,content_context):
    source_ids=set();target_ids=set()
    for oid in ids:
        for image,keys in ((before,source_ids),(after,target_ids)):
            body=s.Parser(image[oid].decode('utf-8-sig')).documents()
            keys.update(native_object_reader.metadata_reference_counts(body).keys()-{s.ZERO})
    if target_ids&removed:raise ValueError('Relocated subsystem Content references deleted metadata')
    for keys,side in ((source_ids,'before'),(target_ids,'after')):
        keys.difference_update(row['owner_id'] for oid in ids&content_context.keys()
                               for row in content_context[oid][side].values())
    source_missing=(source_ids|target_ids)-source_records.keys()
    for oid in sorted(source_missing & state['objects'].keys()):
        if rows.get(oid)!=state['objects'][oid]:
            raise ValueError('Relocated subsystem reference version changed: '+oid)
        source_records[oid]=record(data,oid,frozen)
    if source_ids-source_records.keys():
        raise ValueError('Relocated subsystem has an unverified source Content reference')
    for oid in sorted(target_ids-target_records.keys()):
        if oid not in source_records:
            raise ValueError('Relocated subsystem has an unverified final Content reference: '+oid)
        target_records[oid]=dict(source_records[oid])
    before.update(cf_records.read_records(source,((source_ids|target_ids)&source_records.keys())-before.keys()))
    after.update(cf_records.read_records(target,target_ids-after.keys()))


def opaque_root_links(root,frame,snapshot,before,after,streams,platform):
    """Bind changed resources to the current native stream map and payloads."""
    from crs_tools.changes import external_dependencies
    from crs_tools.formats import module_stream
    source=s.Parser(before[root].decode('utf-8-sig')).documents()
    common=native_configuration_reader.contained_objects(source,root,platform)[native_configuration_reader.ROOT_FEATURE_CLASS]
    identities=native_streams.identities(frame.metadata)
    if (common not in identities or s.val(frame.metadata[2])!=native_configuration_reader.ROOT_CLASS
            or any(key.partition('.')[0] not in (root,common) for key in streams)):
        raise ValueError('Invalid resource owner for opaque configuration root')
    payloads=external_data.extract_many(s.decode_storage(snapshot),{root},partial_externals=True)[root]
    original=streams&before.keys()
    saved={row['name']:s.inflate(base64.b64decode(row['data'],validate=True)) for row in payloads['externals'] if row['name'] in streams}
    if set(saved)!=original or any(before[key]!=raw for key,raw in saved.items()):
        raise ValueError('Changed root resources need matching current snapshot payloads')
    owner=dict(kind='Configuration',object_id=root);assets={root:owner,common:owner};links={}
    for key,role in native_streams.roles('Configuration',root,streams,assets).items():
        if role in native_streams.STRUCTURED_ROLES:
            links[key]=tuple(external_dependencies.stream_references('Configuration',root,image[root],{key:image[key]},assets) if key in image else set()
                             for image in (before,after))
        elif role=='module':
            old=module_stream.module_companions(before[key]) if key in before else None
            new=module_stream.module_companions(after[key]) if key in after else None
            if not (old==new if old is not None and new is not None else module_stream.default_module_companions(old or new)):
                raise ValueError('Root resource module changed non-text companions')
        elif native_streams.bootstrap_route(assets,key) is None:
            raise ValueError('Unsupported structural root resource role: '+role)
    return links


def prepare(request,review):
    with partial_artifact.verified_artifact(request,review,'partial-structure-compilation') as checked:
        review,basis,data,state,source,rows,objects,directory,version=checked
        frozen=Path(basis['baseline_directory']);structure=reviewed_structure(review,data,frozen,directory/'submitted',source=source)
        supplied_records=review.get('supplied_form_records',[])
        if not isinstance(supplied_records,list) or any(not isinstance(key,str) for key in supplied_records):
            raise ValueError('Invalid supplied form record list')
        supplied=partial_form_files.stored_supplied_form_routes(data,structure) if supplied_records else {}
        created_forms={key:route for key,route in partial_form_files.created_form_routes(structure).items()
                       if key in supplied_records} if supplied_records else {}
        if supplied_records!=sorted(supplied.keys()|created_forms.keys()):
            raise ValueError('Supplied form records differ from the stored lifecycle target files')
        resource_records,compiled_records=partial_artifact.reviewed_resources(review)
        from crs_tools.build.partial_structure_compilation import file_changes

        changed_files,_=file_changes(data,structure['plan'])
        checked_indexes=projected_index_export.changed_structure_routes(
            data,structure,changed_files,frozen,lambda keys:cf_records.read_records(source,keys))
        if compiled_records!=sorted(checked_indexes.keys()-set(resource_records)):
            raise ValueError('Compiled additional index records differ from the stored lifecycle target files')
        supplied_resources={}
        created_resources={}
        if resource_records:
            from crs_tools.changes import calculation_link_retention
            supplied_resources=calculation_link_retention.stored_workspace_routes(
                data,structure['plan'],changed_files&structure['files'].keys())
            created_resources={key:route for key,route in calculation_link_retention.workspace_routes(
                structure['data'],structure['plan']['new_ids'],structure['files'],existing=False).items() if key in resource_records}
            if resource_records!=sorted(supplied_resources.keys()|created_resources.keys()|checked_indexes.keys()):
                raise ValueError('Supplied resource records differ from the stored lifecycle target files')
        new=set(review['new_ids']);removed=set(review['removed_ids']);selected=set(review['object_ids'])
        supplied_bodies=set(external_native_donor.reviewed_bodies(review))
        projected_owners=external_native_donor.stored_projected_owner_ids(data,frozen,structure,selected-new)-supplied_bodies
        ordered_owners=supplied_bodies|projected_owners
        retired_roots,retired_members=external_native_donor.branch_removals(data['objects'],removed,ordered_owners)
        native_forms,native_form_bodies,native_form_streams=external_native_donor.partial_existing_forms(
            data,frozen,structure,supplied_bodies)
        kept_registrations=set(review.get('retained_external_registration_ids',()))
        created_branches=review.get('created_external_branches',review.get('created_external_tables',{}))
        created_members=external_native_donor.creation_members(structure['data']['objects'],structure['files'],created_branches,new)
        dependency_members=created_members.keys()|{oid for oid in supplied_bodies
            if data['objects'][oid]['definition']['kind']=='ExternalDataSource'}
        branch_dependencies=external_native_donor.dependency_owners(
            data,frozen,structure,dependency_members,source,review['platform'])
        if branch_dependencies!=review.get('external_branch_dependencies',[]):
            raise ValueError('External branch dependencies differ from the verified target declarations')
        compile_structure=external_native_donor.root_compilation_projection(
            data,frozen,structure,created_branches,created_members)
        mixed_root=compile_structure is not structure
        table_owners=set(created_branches.values())
        root=state['root_id']
        opaque_root_sources=external_native_donor.opaque_root_additions(data,created_branches)
        xml_owners=table_owners-{root} if opaque_root_sources else table_owners
        if supplied_bodies or xml_owners:
            external_native_donor.verify_workspace_paths(
                {oid:data['objects'][oid]['definition']['path'] for oid in supplied_bodies|xml_owners},objects)
        registrations=structure['plan'].get('root_registrations',{})
        root_changes=root_registration_edits.has_edits(structure['plan'])
        root_streams=set(structure['plan'].get('opaque_root_streams',()))
        root_retargets=structure['plan'].get('opaque_root_retargets',{})
        opaque_root=root_changes or bool(root_streams)
        help_routes=structure['plan'].get('opaque_help_streams',{})
        module_routes=structure['plan'].get('opaque_form_modules',{})
        template_routes=structure['plan'].get('opaque_template_streams',{})
        index_routes=structure['plan'].get('opaque_index_streams',{})
        resource_owner_routes=object_resources.compiler_resource_routes(structure['plan'])
        native_subsystem_content=structure['plan'].get('native_subsystem_content_retargets',{})
        opaque_owners=object_resources.opaque_resource_owners(structure['plan'])
        declarations=selected-opaque_owners-({root} if opaque_root else set())
        opaque_positions=partial_structure.carried_position_ids(structure['plan'])
        opaque_relocations=structure['plan'].get('opaque_relocations',{})
        branch_edits=structure['plan'].get('branch_edits',{})
        branch_content_edits=set(structure['plan'].get('branch_content_edits',()))
        branch_context=review.get('branch_compilation_context')
        if bool(branch_context)!=bool(branch_content_edits):
            raise ValueError('Missing or unexpected relocated subsystem compilation context')
        if branch_context:
            _,_,manifest=partial_structure.branch_bootstrap_inputs(structure,frozen,directory/'compiled.cf',review['platform'])
            if manifest!={key:value for key,value in branch_context.items() if key!='native_collections'}:
                raise ValueError('Relocated subsystem compilation context changed')
            common_attribute_context.verify_current(manifest,objects,root)
            bootstrap_ancestors.verify_current(manifest,objects)
        opaque_removed=set(structure['plan'].get('opaque_root_removal_ids',()))
        opaque_proof=review.get('opaque_root_removals',{})
        if set(opaque_proof)!=opaque_removed:raise ValueError('Opaque removal proof scope changed')
        if objects.keys()!=state['objects'].keys():raise ValueError('Stored lifecycle source inventory changed; refresh partial basis')
        common_attribute_context.verify_current(review['compilation_context'],objects,root)
        bootstrap_ancestors.verify_current(review['compilation_context'],objects)
        if structure['plan'].get('root_renames'):
            root_registration_edits.verify_renames(data,structure['plan']['root_renames'],objects,registrations or {},
                structure['plan']['new_objects'])
        required=(set(review['compilation_context']['object_ids'])-new)|removed|opaque_positions|opaque_relocations.keys()|opaque_owners
        required.update(set(review['compilation_context'].get('external_type_owners',()))-new)
        source_type_owners=bootstrap_context.source_type_owners(data,frozen,(declarations|branch_content_edits)-new,
                                                              source=source,platform=request['platform'])
        if source_type_owners!=review.get('source_type_owners',[]):
            raise ValueError('Stored lifecycle source type owners changed')
        required.update(source_type_owners)
        required.update(branch_dependencies)
        required.update(ordered_owners|table_owners|native_forms.keys()|kept_registrations)
        positioned=review.get('collection_position_ids',[])
        if not isinstance(positioned,list) or any(not isinstance(oid,str) or oid not in rows or oid in removed for oid in positioned):
            raise ValueError('Invalid native external collection position IDs')
        required.update(positioned)
        required.update(route['owner_id'] for route in supplied.values())
        required.update(route['owner_id'] for route in supplied_resources.values())
        required.update(route['owner_id'] for route in checked_indexes.values() if route['owner_id'] not in new)
        exchange_targets=structure['plan'].get('exchange_plan_target_context',{})
        required.update(partial_exchange_content.owner_ids(exchange_targets))
        if branch_context:
            required.update((set(branch_context['object_ids'])|set(branch_context.get('external_type_owners',())))-new)
        for oid in required:
            if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Stored lifecycle source changed; refresh partial basis: '+oid)
        snapshots=request.get('snapshots',{})
        if not required<=snapshots.keys():raise ValueError('Missing stored lifecycle source snapshots')
        frames={}
        for oid in required:
            frame=contexts.read(dict(snapshot=snapshots[oid]),oid,context_objects=objects)
            compiled_metadata.validate_graph(frame,oid,objects,allow_bound_dependency=True);frames[oid]=frame
        prior,prior_service=cf_records.record_fingerprints(source)
        current,current_service=cf_records.record_fingerprints(directory/'compiled.cf')
        kept=external_native_donor.unchanged_form_records(native_forms,native_form_bodies,native_form_streams)|kept_registrations
        if kept:
            prior_versions=repository_cache.versions(prior_service['versions'])
            current_versions=repository_cache.versions(current_service['versions'])
            if any(prior.get(key)!=current.get(key) or prior_versions.get(key)!=current_versions.get(key) for key in kept):
                raise ValueError('Native external changes changed a preserved repository record')
        if (current.keys()-prior.keys()!=set(review['added_records']) or prior.keys()-current.keys()!=set(review['removed_records'])
                or {name for name in current.keys()&prior.keys() if current[name]!=prior[name]}-repository_cache.SERVICE!=set(review['changed_records'])
                or any(current[key]!=prior[key] for key in ('root','version'))):
            raise ValueError('Stored lifecycle CF differs outside its reviewed records')
        lifecycle=review.get('resource_lifecycle',{})
        entries=review.get('new_entries',{})
        if entries.keys()!=set(review['added_records']):raise ValueError('Stored lifecycle new coverage differs from CF additions')
        for key,row in entries.items():
            route=lifecycle.get('new_streams',{}).get(key)
            if row['owner_id'] not in new and (route is None or route['owner_id']!=row['owner_id']):
                raise ValueError('Unrequested native resource addition: '+key)
        for key in review['removed_records']:
            owner=data['entries'][key]['owner_id'];route=lifecycle.get('removed_streams',{}).get(key)
            if owner not in removed and (route is None or route['owner_id']!=owner):raise ValueError('Unrequested native resource deletion: '+key)
        source_records={oid:record(data,oid,frozen) for oid in required if data['objects'][oid]['definition']}
        target_records={oid:dict(value) for oid,value in source_records.items() if oid not in removed}
        for oid in declarations|branch_content_edits:
            definition=structure['data']['objects'][oid]['definition'];name=definition['path']
            node=partial.metadata(directory/'submitted'/name,oid,review['submitted_files'][name]['sha256'])
            target_records[oid]=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,
                parent_id=structure['data']['objects'][oid]['parent_id'],node=node,xml=structure['files'][name].decode('utf-8-sig'))
            if oid not in new:compiled_metadata.inline_changes(source_records[oid]['node'],node,allow_stored=True,allow_rename=oid in review.get('relocated_objects',{}))
        before=cf_records.read_records(source,required)
        for oid,frame in frames.items():
            if s.inflate(frame.data)!=before[oid]:raise ValueError('Stored lifecycle source body differs from current snapshot: '+oid)
        if opaque_proof:
            opaque_root_removals.verify_context(data,before,opaque_proof,objects,state,review['platform'])
        after=cf_records.read_records(directory/'compiled.cf',set(target_records)|set(review['added_records'])|set(review['changed_records'])
            |{root}|opaque_positions|opaque_relocations.keys()|opaque_owners
            |((help_routes.keys()|module_routes.keys()|resource_owner_routes.keys()|template_routes.keys()|index_routes.keys())&current.keys()))
        ordinary_after=after
        registered={}
        if created_branches or retired_roots or ordered_owners:
            ordinary_branches={oid:parent for oid,parent in created_branches.items() if oid not in opaque_root_sources}
            registered=external_native_donor.register_stored_lifecycle(
                before,review['platform'],data,frozen,structure,ordinary_branches,retired_roots,ordered_owners)
            if mixed_root:
                root_additions={oid for oid,parent in created_branches.items() if parent==root}
                if after[root]!=external_native_donor.merge_root_registrations(
                        after[root],registered.pop(root),root,review['platform'],root_additions):
                    raise ValueError('Compiled root lacks the verified external source registrations')
                ordinary_after=after|{root:external_native_donor.project_compiled_root(
                    before[root],after[root],root,review['platform'],root_additions)}
            if any(after[oid]!=raw for oid,raw in registered.items() if oid not in supplied_bodies):
                raise ValueError('Projected external registrations changed other native owner bytes')
            branch_help=external_native_donor.creation_help(structure['data']['objects'],structure['files'],created_members)
            external_native_donor.verify_created(after,review['platform'],structure['data']['objects'],created_members,
                {name for name in current if name.partition('.')[0] in created_members and '.' in name},created_help=branch_help)
            for key,route in branch_help.items():
                entry=entries.get(key,{})
                if entry.get('owner_id')!=route['owner_id'] or set(entry.get('outputs',()))!=route['outputs']:
                    raise ValueError('Supplied Help stream is not owned by its new form: '+key)
            function_members=structure.get('supplied_function_members',{})
            for oid in (created_members.keys()|supplied_bodies)&function_members.keys():
                native_external_functions.verify_external_functions(
                    after[oid],oid,function_members[oid],review['supplied_external_functions'][oid])
        if supplied_bodies:
            scope=rows|{oid:structure['data']['objects'][oid] for oid in created_members}
            external_native_donor.verify_collections(before,after,review['platform'],supplied_bodies,scope,
                registered=registered,removed=retired_members)
        expected_positions=external_native_donor.collection_position_ids(
            before,registered,data['objects'],review['platform'])
        if positioned!=sorted(expected_positions):
            raise ValueError('Native external collection positions differ from the reviewed registrations')
        for key,route in checked_indexes.items():
            projected_index_export.verify_target(route,after[route['owner_id']],after[key],structure['files'][route['path']],label='Partial compiled')
        partial_exchange_content.verify(exchange_targets,source,directory/'compiled.cf')
        if content:=structure['plan'].get('subsystem_content_context'):
            keys=partial_subsystem_content.interface_keys(content)
            old_interfaces=keys&prior.keys()
            before.update(cf_records.read_records(source,old_interfaces-before.keys()))
            after.update((key,before[key]) for key in old_interfaces&current.keys() if prior[key]==current[key])
        if rights:=structure['plan'].get('role_rights_context'):
            before.update(cf_records.read_records(source,rights.keys()&prior.keys()-before.keys()))
        if native_subsystem_content:
            native_owner_paths.verify_current_ancestors(
                data,native_subsystem_content,rows,state,objects,label='Subsystem Content')
            for oid,route in native_subsystem_content.items():
                if (s.val(frames[oid].metadata[9])!=route['owner_name']
                        or after[oid]!=partial_subsystem_content.rebind_native(before[oid],route['references'])):
                    raise ValueError('Native Subsystem Content differs outside its verified replacement: '+oid)
        if resource_owner_routes:
            native_owner_paths.verify_current_ancestors(data,resource_owner_routes,rows,state,objects,label='Resource owner')
            before.update(cf_records.read_records(source,resource_owner_routes.keys()&prior.keys()))
            for key,route in resource_owner_routes.items():
                oid=route['owner_id']
                label=route['codec']
                if oid in native_subsystem_content:
                    native_owner_paths.verify_stream_snapshot(key,route,frames[oid],snapshots[oid],before.get(key),label=label)
                else:
                    native_owner_paths.verify_snapshot(key,route,frames[oid],snapshots[oid],before,after,label=label)
        if help_routes:
            opaque_help.verify_current_ancestors(data,help_routes,rows,state,objects)
            opaque_help.source_owners(data,review['platform'],source,help_routes)
            before.update(cf_records.read_records(source,help_routes.keys()&prior.keys()))
            for key,route in help_routes.items():
                oid=route['owner_id']
                opaque_help.verify_snapshot(key,route,frames[oid],snapshots[oid],before,after)
        if index_routes:
            native_owner_paths.verify_current_ancestors(data,index_routes,rows,state,objects,label='Additional indexes')
            before.update(cf_records.read_records(source,index_routes.keys()&prior.keys()))
            for key,route in index_routes.items():
                oid=route['owner_id']
                native_owner_paths.verify_snapshot(key,route,frames[oid],snapshots[oid],before,after,label='Additional indexes')
                opaque_indexes.verify_stream(after[key],route['after'])
        if template_routes:
            from crs_tools.changes import opaque_templates

            native_owner_paths.verify_current_ancestors(data,template_routes,rows,state,objects,label='Template')
            opaque_templates.source_owners(data,source,review['platform'],template_routes)
            before.update(cf_records.read_records(source,template_routes.keys()&prior.keys()))
            for key,route in template_routes.items():
                oid=route['owner_id']
                native_owner_paths.verify_snapshot(key,route,frames[oid],snapshots[oid],before,after,label='Template')
        opaque_form_graph={}
        if module_routes:
            native_owner_paths.verify_current_ancestors(data,module_routes,rows,state,objects,label='Form module')
            partial_form_files.verify_opaque_paths(data,source,review['platform'],module_routes)
            before.update(cf_records.read_records(source,module_routes))
            targets=partial_form_files.route_targets(module_routes,structure['files'],structure['plan'].get('renamed_paths',{}))
            for key,route in module_routes.items():
                oid=route['owner_id']
                native_owner_paths.verify_snapshot(key,route,frames[oid],snapshots[oid],before,after,label='Form module')
                retargets=partial_form_files.retarget_pairs(structure['plan'].get('form_type_retargets',{}),
                    structure['plan'].get('form_path_retargets',{}),key)
                if partial_form_files.verify_opaque_edit(data,frozen,targets,route,before[key],after[key],retargets=retargets):
                    opaque_form_graph[key]=route
        partial_structure.verify_stationary_content(structure['plan'].get('stationary_content_retargets',{}),
                                                    before,after,data['objects'],structure['files'])
        partial_structure.verify_stationary_types(structure['plan'].get('stationary_type_retargets',{}),before,after)
        for oid,proof in opaque_relocations.items():
            verify_relocated_source(data,state['objects'],oid,proof,frames[oid],before[oid])
            if oid in branch_edits:
                partial_structure.verify_relocated_body(oid,source_records[oid]['kind'],before[oid],after[oid],proof,
                    reference_targets=objects.keys()|new if oid in branch_content_edits else (),
                    retargets=structure['plan'].get('branch_content_retargets',{}).get(oid))
            elif before[oid]!=after[oid]:
                raise ValueError('Renamed child differs from current native snapshot: '+oid)
        if branch_context:
            retained_collections={oid:native_collections.verify(before[oid],after[oid],oid,'Subsystem',
                review['platform'],opaque_relocations[oid]['children']) for oid in sorted(branch_content_edits)}
            if retained_collections!=branch_context.get('native_collections'):
                raise ValueError('Relocated subsystem collection proof changed')
            bind_branch_reference_records(branch_content_edits,data,rows,state,removed,frozen,source,directory/'compiled.cf',
                source_records,target_records,before,after,structure['plan'].get('subsystem_content_context',{}))
        retired=removed|{value for row in opaque_proof.values() for value in row['generated']}
        root_links={}
        if root_changes:
            proof=native_collections.verify_root_transplant(before[root],after[root],root,review['platform'],
                root_registration_edits.children(data),root_registration_edits.replacements(registrations),
                carried=structure['plan'].get('carried_root_members'),default_roles=structure['plan'].get('root_default_roles'),
                default_language=structure['plan'].get('root_default_language'),text_properties=structure['plan'].get('root_properties'))
            if proof!=review.get('root_collection_proof'):raise ValueError('Stored lifecycle root collection proof changed')
        elif data['objects'][root]['definition'] is None and after[root]!=before[root]:
            raise ValueError('Stored lifecycle changed the opaque configuration root')
        exchange=structure['plan'].get('standalone_exchange')
        retained_resources=structure['plan'].get('retained_root_resources',{})
        versions={}
        if retained_resources or exchange and 'retained_version' in exchange:
            records=cf_records.read_records(directory/'compiled.cf',{'versions'})
            versions=repository_cache.versions(records['versions'])
        if exchange:
            key=exchange['key']
            if key not in after:after.update(cf_records.read_records(directory/'compiled.cf',{key}))
            standalone_exchange.verify(after[key],exchange,version=versions.get(key))
        if retained_resources:
            partial_resource_files.verify_retained_root_resources(retained_resources,
                lambda keys:cf_records.read_records(directory/'compiled.cf',keys),versions,review['platform'])
        if opaque_root:
            streams={key for key in review['changed_records'] if key!=root and data['entries'][key]['owner_id']==root}
            if streams-root_streams:
                raise ValueError('Stored lifecycle changed unreviewed root resource streams')
            root_deletions=set(structure['plan'].get('root_resource_removals',()))
            additions={key:route for key,route in lifecycle.get('new_streams',{}).items() if key in root_streams}
            for key,route in additions.items():
                submitted={name for name in structure['files'] if object_resources.matches(route,name)}
                if (key not in entries or key in rows[root]['externals'] or entries[key]['status']!='supported'
                        or route['path'] not in submitted or set(entries[key]['outputs'])!=submitted):
                    raise ValueError('New root resource differs from the verified native stream map')
            if streams or root_deletions:before.update(cf_records.read_records(source,streams|root_deletions))
            if streams or root_deletions or additions:
                root_links=opaque_root_links(root,frames[root],snapshots[root],before,after,streams|root_deletions|additions.keys(),review['platform'])
            partial_resource_files.verify_new_root_modules({key:route for key,route in additions.items() if route['codec']=='Module'},
                after,structure['files'])
            if root_retargets:
                links=dict(root_links)
                unchanged=root_retargets.keys()-root_links.keys()
                if unchanged:
                    references=partial_resource_files.opaque_root_references(data,
                        lambda names:cf_records.read_records(source,names),unchanged,review['platform'])
                    links.update((key,(refs,refs)) for key,refs in references.items())
                proof=partial_resource_files.root_reference_delta(root_retargets,links,
                    retired=object_resources.retired_identities(source_records,target_records,retired))
                if proof!=review.get('opaque_root_reference_changes'):raise ValueError('Opaque root reference proof changed')
        support_delta=structure['plan'].get('vendor_support_delta')
        if support_delta:
            bindings=structure['data']['vendor_support']
            version_rows=cf_records.read_records(directory/'compiled.cf',{'versions'})
            versions=repository_cache.versions(version_rows['versions'])
            partial_vendor_support.verify_topology(bindings,support_delta['removed'],current,versions)
            for key in support_delta.get('renamed',{}).keys()-support_delta['changed'].keys():
                if versions[key]!=data['entries'][key]['version']:
                    raise ValueError('Renamed vendor attachment changed its native version: '+key)
            partial_vendor_support.verify_transition(data,dict(bindings=bindings,delta=support_delta),review['submitted_files'],after,
                added=review['added_records'],changed=review['changed_records'],removed=review['removed_records'])
        else:
            replacement=partial_vendor_support.submitted_replacement(data,directory/'submitted',review['submitted_files'])
            partial_vendor_support.verify_replacement(data,replacement,review['changed_records'],after,removed=review['removed_records'])
        withheld=ordered_owners|table_owners|created_members.keys()|native_forms.keys()|kept_registrations
        if mixed_root or opaque_root_sources:withheld.discard(root)
        bodies=partial_structure.compilation_bodies(data,frozen,compile_structure,withheld=withheld)
        preserved_classes=bootstrap_context.unchanged_classes(data,frozen,compile_structure,bodies)
        retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,
            lambda names:{name:before[name] for name in names},retired)
        if review.get('retargeted_bodies',{})!=retargeted_bodies:raise ValueError('Stored lifecycle metadata reference proof changed')
        value_proof=predefined_rebinding.proof(source_records,target_records,data['entries'],structure['files'],selected-new,
            lambda names:cf_records.read_records(source,names),platform=review['platform'])
        if review.get('retargeted_values',{})!=value_proof:raise ValueError('Stored lifecycle predefined reference proof changed')
        preserved_bodies=compilation.unchanged_metadata(data,frozen,structure['files'],selected-new)-set(review['owner_ids'])-retargeted_bodies.keys()-value_proof.get('bodies',{}).keys()
        preserved_bodies.update(kept_registrations)
        preserved={}
        for oid in sorted(preserved_classes.keys()-preserved_bodies):
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            preserved[oid]=native_collections.verify(before[oid],ordinary_after[oid],oid,data['objects'][oid]['definition']['kind'],
                review['platform'],children,classes=preserved_classes[oid])
        if preserved!=review['compilation_context'].get('native_collections',{}):raise ValueError('Stored lifecycle collection preservation proof changed')
        external_forms=external_form_creation.partial_plan(data,frozen,structure,
            supplied_forms=created_members.keys()|native_forms.keys(),supplied_removals=retired_members,
            projected_owners=projected_owners)
        for owner,rule in external_forms.items():
            projected=external_form_creation.partial_group(before[owner],owner,review['platform'],rule,
                registered=registered[owner] if owner in projected_owners else None)
            if after[owner]!=external_form_creation.bind_owner_patch(projected,after[owner],owner,rule['properties']):
                raise ValueError('External form registrations changed other native owner bytes: '+owner)
        moved_forms=external_form_creation.form_moves(external_forms)
        for oid,rule in moved_forms.items():
            if after[oid]!=external_form_creation.bind_owner_patch(before[oid],after[oid],oid,rule['properties']):
                raise ValueError('External form rename changed other native form bytes: '+oid)
        moved_routes,moved_targets=external_form_creation.relocated_resources(moved_forms,structure['files'])
        if moved_routes:
            label='Relocated form'
            native_owner_paths.verify_current_ancestors(data,moved_routes,rows,state,objects,label=label)
            partial_form_files.verify_opaque_paths(data,source,review['platform'],moved_routes)
            before.update(cf_records.read_records(source,moved_routes.keys()-before.keys()))
            after.update(cf_records.read_records(directory/'compiled.cf',moved_routes.keys()-after.keys()))
            for key,route in moved_routes.items():
                oid=route['owner_id']
                native_owner_paths.verify_stream_snapshot(key,route,frames[oid],snapshots[oid],before[key],label=label)
                retargets=partial_form_files.retarget_pairs(structure['plan'].get('form_type_retargets',{}),
                    structure['plan'].get('form_path_retargets',{}),key)
                partial_form_files.verify_opaque_edit(
                    data,frozen,moved_targets,route,before[key],after[key],retargets=retargets)
        moved_help,_=external_form_creation.relocated_help(moved_forms,structure['files'])
        if moved_help:
            label='Relocated Help'
            opaque_help.verify_current_ancestors(data,moved_help,rows,state,objects)
            opaque_help.source_owners(data,review['platform'],source,moved_help)
            before.update(cf_records.read_records(source,moved_help.keys()&prior.keys()-before.keys()))
            for key,route in moved_help.items():
                oid=route['owner_id']
                native_owner_paths.verify_stream_snapshot(key,route,frames[oid],snapshots[oid],before.get(key),label=label)
        for oid,row in review['compilation_context'].get('external_source_functions',{}).items():
            if oid not in review.get('supplied_external_functions',{}):
                native_external_functions.verify_external_descriptor(oid,row,frames[oid].metadata)
            native_external_functions.verify_external_functions(after[oid],oid,row['members'],native_external_functions.external_function_signature(row))
        carried_proof={}
        for oid,collections in compile_structure['plan'].get('carried_collections',{}).items():
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            _,carried_proof[oid]=native_collections.restore_members(before[oid],ordinary_after[oid],oid,
                data['objects'][oid]['definition']['kind'],review['platform'],children,collections,reviewing=True)
        if carried_proof!=review['compilation_context'].get('carried_collection_proof',{}):
            raise ValueError('Stored lifecycle carried collection proof changed')
        # Read only structured companions for dependency checks. Unchanged
        # opaque/module payloads remain version references in the packet.
        source_assets=native_asset_owners.asset_owners(source_records)
        removed_streams=review.get('resource_lifecycle',{}).get('removed_streams',{})
        for oid in declarations-new:
            roles=native_streams.roles(source_records[oid]['kind'],oid,rows[oid]['externals'],source_assets)
            needed={name for name,role in roles.items() if role in native_streams.STRUCTURED_ROLES}
            needed.update(name for name in review['changed_records'] if data['entries'][name]['owner_id']==oid and name!=oid)
            needed.update(name for name,row in removed_streams.items() if row['owner_id']==oid)
            before.update(cf_records.read_records(source,needed));after.update(cf_records.read_records(directory/'compiled.cf',needed-removed_streams.keys()))
            changed_streams={name for name in set(review['changed_records'])|removed_streams.keys() if data['entries'][name]['owner_id']==oid and name!=oid}
            if changed_streams:
                payloads=external_data.extract_many(s.decode_storage(snapshots[oid]),{oid},partial_externals=True)[oid]
                saved={row['name']:s.inflate(base64.b64decode(row['data'],validate=True)) for row in payloads['externals'] if row['name'] in changed_streams}
                if set(saved)!=changed_streams or any(saved[name]!=before[name] for name in changed_streams):
                    raise ValueError('Changed stored lifecycle streams need matching current payloads')
        for key,route in supplied.items():
            retargets=partial_form_files.retarget_pairs(structure['plan'].get('form_type_retargets',{}),
                structure['plan'].get('form_path_retargets',{}),key)
            partial_form_files.verify_opaque_edit(data,frozen,structure['files'],route,before[key],after[key],retargets=retargets)
        branch_forms={key:route for key,route in partial_form_files.created_form_routes(structure).items()
                      if route['owner_id'] in created_members}
        for key,route in (created_forms|branch_forms).items():
            if entries.get(key,{}).get('owner_id')!=route['owner_id'] or route['path'] not in entries[key]['outputs']:
                raise ValueError('Supplied form stream is not owned by its new form')
            partial_form_files.verify_created_form_module(route,structure['files'],after[key])
        for key,route in created_resources.items():
            if entries.get(key,{}).get('owner_id')!=route['owner_id'] or route['path'] not in entries[key]['outputs']:
                raise ValueError('Supplied calculation resource is not owned by its new plan')
        partial_form_files.verify_retargets(structure['plan'].get('form_type_retargets',{}),
            structure['plan'].get('form_path_retargets',{}),before,after,structure['files'])
        partial_resource_files.verify_reference_retargets(structure['plan'].get('resource_reference_retargets',{}),before,after)
        folder=Path(basis['manifest_file']).parent
        home_forms={}
        root_assets={**partial_resource_files.root_resource_routes(data),**lifecycle.get('new_streams',{})}
        updated=set(review['changed_records'])|entries.keys()
        home_keys={key for key,route in root_assets.items() if route['codec']=='HomePageWorkArea' and key in updated}
        if home_keys:
            from crs_tools.changes import partial_home_page

            old,new_forms=partial_home_page.transition(data,structure['data'],frozen,structure['files'],source,review['platform'])
            home_forms=old|new_forms
            partial_home_page.verify_current(home_forms,state,rows,objects)
            missing=home_forms.keys()-before.keys()
            if missing:before.update(cf_records.read_records(source,missing))
            missing=home_forms.keys()-removed-after.keys()
            if missing:after.update(cf_records.read_records(directory/'compiled.cf',missing))
            for key in home_keys:
                if key in data['entries'] and old:
                    partial_home_page.verify_links(old,cf_records.read_records(source,{key})[key])
                partial_home_page.verify_links(new_forms,after[key])
        binding=dict(data,entries=dict(data['entries'],**review.get('new_entries',{})))
        dto=bind_compiled(request,review,binding,state,rows,objects,frames,source_records,target_records,before,after,structure,snapshots,required,source,
            folder,root_links=root_links,opaque_form_graph=opaque_form_graph,native_home_forms=home_forms,
            compiled_cf=directory/'compiled.cf')
        for name,key in [('compiled.cf','compiled_cf_sha256'),('changes.diff','diff_sha256')]:
            if limits.file_digest(directory/name)!=review[key]:raise ValueError('Stored lifecycle artifact changed during binding')
        if limits.file_digest(directory/'review.json')!=request['review_sha256'] or limits.file_digest(source)!=basis['cf_sha256']:
            raise ValueError('Stored lifecycle source changed during binding')
        return dto


def verify_relocated_source(data,rows,oid,proof,frame,body):
    metadata=frame.metadata
    if ((s.val(metadata[9]),s.val(metadata[3]))!=(proof['name'],proof['parent_id'])
            or dict(metadata_context.children(metadata))!=proof['children']
            or repository_cache.digest(body)!=proof['body_sha256']
            or set(rows[oid]['externals'])|{oid}!=set(data['objects'][oid]['entries'])):
        raise ValueError('Renamed child differs from current native snapshot: '+oid)


def _cached_identity_bodies(cache, repository_id, platform, root, rows, ids):
    """Reuse only version-matched members for collision detection, never packet input."""
    if cache is None or not ids or not repository_id:
        return {}
    index=cache.load_index(keyed=True)
    if (index['repository_id'],index['platform'],index['root_id'])!=(repository_id,platform,root):
        return {}
    matches={oid for oid in ids if oid in rows and index['objects'].get(oid)==rows[oid]}
    result={}
    for oid,packed in cache.selected(index,matches).items():
        body=s.inflate(packed)
        if repository_cache.digest(body)!=index['entries'][oid]:
            raise ValueError('Cached identity body checksum mismatch: '+oid)
        result[oid]=body
    return result


def bind_compiled(request,review,data,state,rows,objects,frames,source_records,target_records,before,after,structure,snapshots,required,source,folder,*,read_source=None,ensure_declaration=None,on_projected=None,root_links=None,reorders=None,iter_source_bodies=None,opaque_form_graph=None,native_home_forms=None,compiled_cf=None,compact_root=False):
    """Shared graph allocation/packet binding for CF-backed or addressed records."""
    new=set(review['new_ids']);removed=set(review['removed_ids']);selected=set(review['object_ids'])
    registrations=structure['plan'].get('root_registrations')
    root_streams=set(structure['plan'].get('opaque_root_streams',()))
    opaque_root=root_registration_edits.has_edits(structure['plan']) or bool(root_streams)
    carried=structure['plan'].get('carried_root_members',{})
    opaque_positions=partial_structure.carried_position_ids(structure['plan'])
    opaque_relocations=structure['plan'].get('opaque_relocations',{})
    opaque_routes=object_resources.opaque_resource_routes(structure['plan'])
    resource_owner_routes=object_resources.compiler_resource_routes(structure['plan'])
    native_subsystem_content=structure['plan'].get('native_subsystem_content_retargets',{})
    opaque_owners={oid:{} for oid in native_subsystem_content}
    for key,route in opaque_routes.items():
        opaque_owners.setdefault(route['owner_id'],{})[key]=route
    branch_edits=structure['plan'].get('branch_edits',{})
    branch_content_edits=set(structure['plan'].get('branch_content_edits',()))
    opaque_metadata_only=opaque_positions|opaque_relocations.keys()
    opaque_proof=review.get('opaque_root_removals',{})
    opaque_generated={oid:set(row['generated']) for oid,row in opaque_proof.items()}
    deleted_types=set().union(*opaque_generated.values())
    retired=removed|deleted_types
    native_positions=partial_structure.carried_positions(structure['plan'])
    resources=object_resources.plan_records(source_records,target_records,structure['files'],entries=data['entries'])
    def source_rows(names):
        missing=set(names)-before.keys()
        extra=(read_source(missing) if read_source is not None else cf_records.read_records(source,missing)) if missing else {}
        return {name:before[name] if name in before else extra[name] for name in names}
    # The binding inventory also contains new streams. Only the original
    # owner descriptor can establish that a submitted stream has old links.
    source_externals={name:entry for name,entry in data['entries'].items()
        if name in rows.get(entry['owner_id'],{}).get('externals',{})}
    existing_resources=resources['whole'] & source_externals.keys()
    retargeted=object_resources.retargeted(source_records,target_records,source_externals,existing_resources,source_rows,retired)
    retargeted.update(object_resources.opaque_reference_retargets(structure['plan']))
    if review.get('retargeted_streams',{})!=retargeted:raise ValueError('Stored lifecycle resource reference proof changed')
    retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,source_rows,retired)
    if review.get('retargeted_bodies',{})!=retargeted_bodies:raise ValueError('Stored lifecycle metadata reference proof changed')
    platform=request['platform']
    value_proof=predefined_rebinding.proof(source_records,target_records,source_externals,structure['files'],selected-new,source_rows,
                                         platform=platform)
    if review.get('retargeted_values',{})!=value_proof:raise ValueError('Stored lifecycle predefined reference proof changed')
    root=state['root_id']
    native_home_forms=native_home_forms or {}
    source_index=compiled_graph.TypeIndex({**native_home_forms,**source_records},before,request['platform'],context=objects,
        native_group_root=root if root not in source_records else None)
    compiled_graph.bind_class_ids(target_records,after)
    source_descriptors={oid:s.val(frame.saved[0][15]) for oid,frame in frames.items()}
    projected,renamed_ids=compiled_metadata.project_renames(objects,{**target_records,**opaque_relocations},source_descriptors)
    contents={}
    for oid in removed:projected.pop(oid)
    known=set(objects)|{s.val(value) for docs in objects.values() for value in docs[0][13][1:]}
    known.update(source_index.owners)
    known.update(metadata_identifiers.class_labels())
    carried_collections=structure['plan'].get('carried_collections',{})
    stable_members=set()
    for collection in [*(registrations or {}).values(),*(row for groups in carried_collections.values() for row in groups.values())]:
        old,final=collection['before'],collection['after']
        if old!=final:stable_members.update(old[index] for index in metadata_context.stable_slots(old,final))
    for oid,(old,final) in native_positions.items():
        header=objects[oid][0]
        if rows.get(oid)!=state['objects'].get(oid):
            raise ValueError('Carried member differs from the current source context: '+oid)
        if s.val(header[4])==root:
            if old!=final and int(s.val(header[10]))!=old:
                raise ValueError('Relocating metadata with a bound repository owner requires matching source header positions')
        elif int(s.val(header[10]))!=old and oid not in stable_members:
            raise ValueError('Carried member differs from the current source context: '+oid)
    for collections in structure['plan'].get('carried_collections',{}).values():
        for row in collections.values():
            if any(s.val(objects[oid][0][9])!=name for oid,name in row['omitted'].items()):
                raise ValueError('Carried member name differs from the current source context')
    if new and carried:
        replacements=root_registration_edits.replacements(registrations)
        for cls,ids in carried.items():
            names={s.val(objects[oid][0][9]).casefold() for oid in ids}
            if any(target_records[oid]['name'].casefold() in names for oid in set(replacements[cls])&new):
                raise ValueError('New root member name collides with a carried object')
    if compact_root:
        plan=structure['plan']
        if (removed or selected-new!={root} or bool(new)!=bool(registrations)
                or not (new or plan.get('root_properties')) or root_streams
                or plan.get('root_default_language') or plan.get('root_default_roles')
                or any(old!=final for old,final in native_positions.values())):
            raise ValueError('Compact root context only supports text and appending new objects')
    checked_identities=required|native_positions.keys() if selected-{root} and not compact_root else required
    cached=_cached_identity_bodies(request.get('_identity_cache'),request.get('sources',{}).get('repository_id'),
        request['platform'],root,rows,checked_identities-required-before.keys())
    for raw in (source_rows(checked_identities-cached.keys())|cached).values():
        known.update(compiled_metadata.guid_counts(s.Parser(raw.decode('utf-8-sig')).documents()))
    creation_objects=dict(projected)
    creation_classes={**source_index.class_inventory,**target_records}
    created_by_parent={}
    if opaque_root:creation_classes[root]=dict(id=root,kind='Configuration',parent_id=s.ZERO)
    for oid in sorted(new,key=lambda key:target_records[key]['path'].count('/')):
        row=target_records[oid];change=dict(object_id=oid,kind=export.runtime_kind(row,target_records),_record=row)
        entry=compiled_creation.allocate(request,change,creation_objects,after,frames[root].saved,target_records,class_inventory=creation_classes)
        declared={oid,*compiled_graph.features(row),*compiled_graph.generated(row)}
        if declared&known:raise ValueError('New stored lifecycle identity collides with source metadata')
        known.update(declared);contents[oid]=entry;creation_objects[oid]=entry.docs;projected[oid]=copy.deepcopy(entry.docs)
        created_by_parent.setdefault(row['parent_id'],set()).add(oid)
    # Project only protocol identity facts. The compiled CF remains the
    # authority for every application property and collection position.
    for oid,row in target_records.items():
        if oid not in selected:continue
        features=compiled_graph.features(row);m=projected[oid][0]
        m[13]=[s.atom(len(features))]+[s.atom(value) for value in features]
        classes={s.val(docs[0][2]) for key,docs in projected.items() if s.val(docs[0][3])==oid}
        groups=native_object_reader.stored_collections(s.Parser(after[oid].decode('utf-8-sig')).documents(),row['kind'],classes)
        if oid in objects:
            m[12]=metadata_context.reconcile_children(objects[oid][0],source_index.facts(oid).children,groups)
        else:m[12]=metadata_context.children_row(groups)
    native_group_root=root if root not in target_records else None
    target_home={oid:row for oid,row in native_home_forms.items() if oid in projected}
    target_index=compiled_graph.TypeIndex({**target_home,**target_records},after,request['platform'],context=projected,native_group_root=native_group_root)
    if root in source_records and root in target_records and before[root]!=after[root]:
        bodies=[s.Parser(image[root].decode('utf-8-sig')).documents() for image in (before,after)]
        counts=[compiled_metadata.guid_counts(body) for body in bodies]
        compiled_dependencies.exclude_default_role_markers(source_index,target_index,bodies,root,counts)
    opaque_relations={}
    template_graph={key:route for key,route in structure['plan'].get('opaque_template_streams',{}).items()
                    if key in before and key in after and before[key]!=after[key]}
    graph_routes=(opaque_form_graph or {})|template_graph
    if graph_routes:
        opaque_relations,_=partial_dependencies.reconcile(request,review,data,state,objects,rows,frames,
            {route['owner_id']:{key} for key,route in graph_routes.items()},source,folder,
            read_source=source_rows,opaque_forms={route['owner_id']:route for route in (opaque_form_graph or {}).values()},
            opaque_templates={route['owner_id']:route for route in template_graph.values()},final_state=(target_records,projected))
    from crs_tools.changes import common_form_attributes
    attributes={oid for oid in selected-new-removed if target_records.get(oid,{}).get('kind')=='CommonAttribute'}
    availability=common_form_attributes.changed_rules(before,after,attributes)
    watchers=common_form_attributes.retained_watchers(objects,availability,removed)
    if watchers:
        retained={name:after[name] for name in watchers.keys() & after.keys()}
        partial_dependencies.verified_form_owners(watchers,rows,state)
        retained.update(source_rows(watchers.keys()-retained.keys()))
        watch_records={}

        def candidate_declaration(oid):
            if oid in target_records:return target_records[oid]['node']
            definition=data['objects'].get(oid,{}).get('definition')
            if oid in removed or definition is None or definition['kind'] in ('Configuration','CommonAttribute'):return None
            if definition['path'] not in data['files'] and ensure_declaration is not None:ensure_declaration(oid)
            if definition['path'] not in data['files']:return None
            if oid not in watch_records:watch_records[oid]=record(data,oid,folder/'xml')
            return watch_records[oid]['node']

        owners=common_form_attributes.retained_owners(retained,watchers,objects,candidate_declaration)
        missing=owners-target_records.keys()
        if any(rows.get(oid)!=state['objects'].get(oid) for oid in missing):
            raise ValueError('Dependent form type owner differs from partial source')
        watcher_index=compiled_graph.TypeIndex(
            {**target_records,**{oid:watch_records[oid] for oid in missing}},
            {**after,**source_rows(missing)},request['platform'],context=projected,native_group_root=native_group_root) if missing else target_index
        common_form_attributes.verify_retained(watcher_index,retained,watchers)
    options=dict(request,_source_types=source_index,_compiled_types=target_index)
    original={};final={}
    # A participant can be an ordinary native reference on either side,
    # even when its declaration is unavailable for the type indexes.
    participants={row['owner_id'] for plan in review.get('exchange_plan_target_context',{}).values()
                  for side in ('before','after') for row in plan[side].values()}
    original.update((oid,oid) for oid in participants & objects.keys())
    final.update((oid,oid) for oid in participants & projected.keys())
    for field,verify in (('command_interface_context',partial_command_interfaces.verify_bindings),
                         ('subsystem_content_context',partial_subsystem_content.verify_bindings),
                         ('role_rights_context',partial_role_rights.verify_bindings)):
        if not (proofs:=structure['plan'].get(field)):continue
        owners={row['owner_id'] for plan in proofs.values() for side in ('before','after') for row in plan[side].values()}
        if any(rows.get(oid)!=state['objects'].get(oid) for oid in owners):
            raise ValueError('Native dependency differs from the current source context')
        before_owners,after_owners=verify(data,structure['data'],source,compiled_cf,request['platform'],proofs,objects,projected)
        original.update(before_owners);final.update(after_owners)
    if original or final:
        # A removed reference can still be present in the body or a
        # different resource of the same object.
        for value,owner in original.items():
            metadata=projected.get(owner)
            if metadata and (value==owner or any(s.val(atom)==value for atom in metadata[0][13][1:])):
                final.setdefault(value,owner)
        options.update(_source_native_feature_owners=original,_compiled_native_feature_owners=final)
    identities=metadata_targets.index(projected)
    renames={oid:(s.val(objects[oid][0][9]),s.val(projected[oid][0][9])) for oid in renamed_ids if s.val(objects[oid][0][9])!=s.val(projected[oid][0][9])}
    reader=native_references.Catalog(options,metadata_targets.Index(identities.targets,renames),source_objects=objects)
    options['_native_references']=reader
    for oid,row in target_records.items():reader.register(oid,after[oid],compiled_graph.features(row))
    if native_group_root is not None:
        features=[s.val(value) for value in objects[root][0][13][1:]]
        reader.register(root,after[root],features)
    lifecycle=review.get('resource_lifecycle',{})
    deltas=set(review['changed_records'])|lifecycle.get('new_streams',{}).keys()|lifecycle.get('removed_streams',{}).keys()
    content_owners={data['entries'][key]['owner_id'] for key in deltas if data['entries'][key]['owner_id'] not in new}
    retargeted_owners={key:source_externals[key]['owner_id'] for key in retargeted.keys()&existing_resources}
    appearance_links=partial_resource_files.unchanged_appearance_retargets(source_records,target_records,
        structure['files'],retargeted_owners,before,after,removed,new)
    graph_only=appearance_links.keys()-content_owners-renamed_ids
    changed=content_owners|renamed_ids|graph_only
    reorders=reorders or {}
    for oid,orders in reorders.items():
        if (oid not in selected&content_owners or oid in new|renamed_ids|removed or oid in retargeted_bodies
                or oid in value_proof.get('bodies',{}) or any(data['entries'][name]['owner_id']==oid for name in deltas-{oid})):
            raise ValueError('Stored reorder also changes object identity, references or resources')
        children=dict(metadata_context.children(frames[oid].metadata))
        native_collections.reorder(before[oid],after[oid],oid,target_records[oid]['kind'],
            request['platform'],children,orders,reviewing=True)
    positions={};order_changes=set();relations={}
    registration_groups={}
    if opaque_root and root in changed:
        docs=copy.deepcopy(projected[root])
        _,groups,_=native_collections.groups(after[root],root,'Configuration',request['platform'],
            root_registration_edits.children(data).values())
        raw=s.Parser(before[root].decode('utf-8-sig')).documents()
        previous=native_object_reader.stored_collections(raw,'Configuration',groups)
        docs[0][12]=metadata_context.reconcile_children(objects[root][0],previous,groups,allow_missing=True)
        if registrations:
            registration_groups={cls:groups[cls] for cls in root_registration_edits.replacements(registrations)}
        streams={key:after.get(key) for key in deltas&root_streams}
        if root_links and any(old!=new for old,new in root_links.values()):
            docs[0][14],_=partial_dependencies.reconcile_opaque_resource_links(data,state,objects,rows,root,after[root],
                root_links,source,folder/'xml',projected=projected,opaque_generated=opaque_generated,native_home_forms=native_home_forms,
                read_source=read_source,ensure_declaration=ensure_declaration)
        if registrations:
            docs[0][14]=root_registration_edits.reconcile_relations(docs[0][14],registrations)
        entry=native_content.compiled_stream_updates(docs,frames[root].saved,after[root],root,streams,platform=platform)
        contents[root]=entry;projected[root]=entry.docs;relations[root]=entry.docs[0][14]
    for oid in selected:
        if oid in opaque_owners:continue
        opaque_owner=opaque_root and oid==root
        groups=registration_groups if opaque_owner else target_index.facts(oid).children
        if not groups:continue
        if oid in new:previous={}
        elif opaque_owner:
            raw=s.Parser(before[oid].decode('utf-8-sig')).documents()
            previous=native_object_reader.stored_collections(raw,'Configuration',groups)
        else:previous=source_index.facts(oid).children
        descriptor=metadata_context.child_groups(objects[oid][0]) if oid in objects else {}
        for cls,children in groups.items():
            members=previous.get(cls,())
            changed_collection=list(members)!=list(children)
            if changed_collection:
                metadata_context.verify_collection_positions(members,children,objects,
                    descriptor=descriptor.get(cls),root=root)
            source_positions={member:index for index,member in enumerate(members)}
            for position,child in enumerate(children):
                if child in new:
                    projected[child][0][10]=s.atom(position)
                    continue
                header=objects[child][0]
                if child not in source_positions:raise ValueError('Stored child has no source native position: '+child)
                moved=source_positions[child]!=position
                if moved:order_changes.add(child)
                if not moved and (s.val(header[4])==root or changed_collection):continue
                if int(s.val(header[10]))!=position:
                    positions[child]=position;changed.add(child)
                    docs=projected[child];header=list(docs[0]);header[10]=s.atom(position)
                    projected[child]=[header,*docs[1:]]
    if not changed<=frames.keys():raise ValueError('Missing current snapshots for stored collection positions')
    bound={oid for oid in changed|removed if s.val(objects[oid][0][4])!=s.ZERO}
    if read_source is None:
        parents={s.val(frames[oid].metadata[3]) for oid in bound}
        if any(rows[parent]!=state['objects'].get(parent) for parent in parents):
            raise ValueError('Root-owned update parent changed; refresh partial basis')
    for oid in bound:
        compiled_metadata.verify_update_owner(frames[oid],oid,objects,root,request['platform'],
            lambda parent: source_rows({parent})[parent])
    opaque_inventory={}
    def native_generated(oid):
        stored=objects[oid][0]
        cls,parent,owner,name=(s.val(stored[field]) for field in (2,3,4,9))
        kind=metadata_identifiers.class_labels()[cls]
        raw=source_rows({oid})[oid]
        native_identity.common_identity(s.Parser(raw.decode('utf-8-sig')).documents(),oid,name)
        identity=metadata_targets.Target(oid,cls,parent,owner,name,frozenset(metadata_context.children(stored)))
        return native_references.known_generated_ids(native_references.Entry(identity,raw,native_references.feature_ids(stored)),
                                                     kind,request['platform'])
    from crs_tools.changes import native_input_context
    verify_input=(native_input_context.owner_verifier(data,state,rows,objects,source_rows,request['platform'],frozen=folder/'xml')
                 if source is not None else None)
    for oid in changed|new:
        if opaque_root and oid==root:continue
        if oid in opaque_owners:
            routes=opaque_owners[oid]
            actual={name for name in deltas if data['entries'][name]['owner_id']==oid}
            content=native_subsystem_content.get(oid)
            allowed=routes.keys()|({oid} if content else set())
            if (actual-allowed or oid in new|(renamed_ids-opaque_relocations.keys())
                    or (oid in actual)!=(content is not None) or not content and before[oid]!=after[oid]):
                raise ValueError('Opaque resource owner changed outside the verified streams: '+oid)
            docs=copy.deepcopy(projected[oid])
            if oid in opaque_relations:docs[0][14]=copy.deepcopy(opaque_relations[oid])
            from crs_tools.changes.external_dependencies import direct_resource_references

            links={}
            for key in actual&resource_owner_routes.keys():
                role=native_streams.CODEC_ROLES[resource_owner_routes[key]['codec']]
                links[key]=(direct_resource_references(role,before[key]) if key in before else set(),
                            direct_resource_references(role,after[key]))
            kind='Subsystem' if content else next(iter(routes.values()))['kind']
            if content:
                replacements=content['references']
                links[oid]=set(replacements),set(replacements.values())
            if any(old!=new_links for old,new_links in links.values()):
                docs[0][14],_=partial_dependencies.reconcile_opaque_resource_links(data,state,objects,rows,oid,after[oid],
                    links,source,folder/'xml',projected=projected,opaque_generated=opaque_generated,
                    read_source=source_rows,owner_kind=kind,native_generated=native_generated)
            updates={key:after.get(key) for key in actual-{oid}}
            entry=native_content.compiled_stream_updates(docs,frames[oid].saved,after[oid],oid,updates,platform=platform)
            if oid in opaque_relocations:
                entry.docs[0][15]=copy.deepcopy(projected[oid][0][15])
            opaque_inventory[oid]=dict(kind=kind)
            contents[oid]=entry;relations[oid]=entry.docs[0][14];projected[oid]=entry.docs
            continue
        if oid in opaque_metadata_only:
            body_changed=before[oid]!=after[oid]
            expected_delta={oid} if body_changed else set()
            allowed_body_edit=(oid in branch_edits and (body_changed or oid in branch_content_edits)
                               and deltas&set(data['objects'][oid]['entries'])==expected_delta)
            if (oid in new or oid in renamed_ids and oid not in opaque_relocations
                    or oid in opaque_positions and positions.get(oid)!=native_positions[oid][1]
                    or oid in branch_edits and not allowed_body_edit
                    or not allowed_body_edit and (oid in content_owners or body_changed)):
                raise ValueError('Carried member changed outside the verified declaration, descriptor or position: '+oid)
            docs=copy.deepcopy(projected[oid])
            entry=native_content.compiled_stream_updates(docs,frames[oid].saved,after[oid],oid,{})
            entry.docs[0][15]=copy.deepcopy(projected[oid][0][15])
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
            if oid in branch_content_edits:
                previous=s.metadata_relations(frames[oid].metadata[14])
                change=dict(object_id=oid,object_xml=target_records[oid]['xml'])
                entry.docs[0][14]=compiled_dependencies.reconcile(options,change,after[oid],after,previous,before[oid],before)
            kind=metadata_identifiers.class_labels()[s.val(docs[0][2])]
            opaque_inventory[oid]=dict(kind=native_streams.family(kind))
            contents[oid]=entry;relations[oid]=entry.docs[0][14];projected[oid]=entry.docs
            continue
        row=target_records[oid];features=compiled_graph.features(row)
        if oid not in new:
            old=source_index.facts(oid)
            if oid in bound:
                compiled_metadata.verify_child_delta(old.children,target_index.facts(oid).children,
                                                     removed,created_by_parent.get(oid,()),order_changes)
            if set(old.features)!={s.val(value) for value in frames[oid].metadata[13][1:]}:raise ValueError('Stored lifecycle source features differ')
            compiled_dependencies.validate_surviving_types(source_records[oid],row)
            if (set(features)-set(old.features))&known:raise ValueError('Changed stored owner has colliding inline identities')
            streams={name:after.get(name) for name in deltas if data['entries'][name]['owner_id']==oid and name!=oid}
            docs=copy.deepcopy(projected[oid]);contents[oid]=native_content.compiled_stream_updates(docs,frames[oid].saved,after[oid],oid,streams,platform=platform)
            compiled_metadata.apply_projected_identity(contents[oid].docs[0], projected[oid][0])
        entry=contents[oid];entry.docs[0][10]=projected[oid][0][10];entry.docs[0][12]=copy.deepcopy(projected[oid][0][12])
        change=dict(object_id=oid,kind=export.runtime_kind(row,target_records),_record=row,object_xml=row['xml'])
        if oid in reorders:
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
        elif oid in positions and oid not in content_owners|renamed_ids|new|graph_only:
            # A sibling's position changes its protocol descriptor only.
            # Keep its verified source relations without recompiling assets;
            # deletion watchers below still inspect retained native references.
            if before[oid]!=after[oid] or streams:raise ValueError('Position-only stored object has content changes')
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
        elif change['kind'].endswith('Form'):
            form_path=str(Path(row['path']).with_suffix('')).replace('\\','/')+'/Ext/Form.xml'
            change['form_xml']=(structure['files'][form_path].decode('utf-8-sig') if form_path in structure['files']
                else request.get('_form_context',{})[oid])
            source_xml=None
            if oid not in new:
                old_path=source_records[oid]['path'][:-4]+'/Ext/Form.xml'
                if old_path in data['files']:
                    source_xml=frozen_bytes(folder/'xml',old_path,data['files'][old_path]).decode('utf-8-sig')
            form_options=native_input_context.scoped_options(options,verify_input,selected|removed,
                (form_path,change['form_xml'],after[oid+'.0']),
                (old_path,source_xml,before[oid+'.0']) if source_xml is not None else None)
            if oid in new:entry=compiled_creation.finalize(form_options,change,entry);contents[oid]=entry
            else:
                owner=next(identity for identity in reader.targets.targets if identity.object_id==row['parent_id'])
                kind='CommonForm' if change['kind']=='CommonForm' else change['kind'][:-4]
                compiled_metadata.validate_form_interface(change['form_xml'],s.Parser(reader.load(owner).body.decode('utf-8-sig')).documents()[0],kind,after[oid+'.0'],form_options,parent=row['parent_id'])
                from crs_tools.changes import metadata_references
                entry.docs[0][14]=metadata_references.form_relations(change['form_xml'],form_options,row['parent_id'],
                    s.metadata_relations(frames[oid].metadata[14]),before[oid+'.0'],s.decode_storage(snapshots[oid]),
                    target_raw=after[oid+'.0'],form_id=oid,source_xml=source_xml)
        else:
            previous=None if oid in new else s.metadata_relations(frames[oid].metadata[14])
            prior=None if oid in new else (source_records[oid]['path'],source_records[oid]['xml'],before[oid])
            scoped=native_input_context.scoped_options(options,verify_input,selected|removed,
                (row['path'],row['xml'],after[oid]),prior)
            entry.docs[0][14]=compiled_dependencies.reconcile(scoped,change,after[oid],after,previous,
                None if oid in new else before[oid],None if oid in new else before)
            if oid in graph_only:
                if before[oid]!=after[oid]:raise ValueError('Retained appearance definition changed: '+oid)
                compiled_dependencies.verify_appearance_graph(oid,previous,entry.docs[0][14],appearance_links[oid])
        relations[oid]=entry.docs[0][14];projected[oid]=entry.docs
    for oid in bound & removed:
        compiled_metadata.verify_deleted_binding(oid,frames[oid].metadata,projected,changed,removed)
    for oid in bound-removed:
        compiled_name=target_index.facts(oid).name if oid in renamed_ids and oid not in opaque_relocations else None
        compiled_metadata.verify_retained_binding(oid,frames[oid].metadata,projected,
                                                  target_name=compiled_name,target_position=positions.get(oid))
    deleted=set(retired)
    for oid in changed-new-opaque_metadata_only-opaque_owners.keys():
        if opaque_root and oid==root:continue
        missing=set(source_index.facts(oid).features)-set(target_index.facts(oid).features)
        deleted.update(missing)
        for feature,values in compiled_graph.generated_owners(source_records[oid]).items():
            if feature in missing:deleted_types.update(values)
    for oid in removed:
        deleted.update(s.val(value) for value in objects[oid][0][13][1:])
        if oid in source_records and compiled_graph.generated(source_records[oid]):
            deleted_types.update(source_index.facts(oid).generated)
    deleted.update(deleted_types)
    final_streams={oid:{row['name'] for row in entry.externals} for oid,entry in contents.items()}
    created_kinds={oid:target_records[oid]['kind'] for oid in new}
    if deleted:
        # Existing watcher reads and protocol graph checks are shared with
        # inline deletions; removed owners themselves must not be scanned.
        consumers={oid:docs for oid,docs in objects.items() if oid not in removed}
        consumers.update((oid,contents[oid].docs) for oid in new)
        partial_dependencies.check_inline_deletions(source,data,state,rows,
            consumers,after,relations,changed,deleted,
            folder,affected=changed|removed,read_source=read_source,ensure_declaration=ensure_declaration,
            target_owners=native_asset_owners.assets(target_index),verify_all_bodies=bool(opaque_proof),
            final_streams=final_streams,created=new,deleted_types=deleted_types,iter_source_bodies=iter_source_bodies)
    predefined_rebinding.check_retained(value_proof,objects,after,source_rows,removed=removed,rows=rows,state=state,
        final_streams=final_streams,created=created_kinds,platform=platform)
    plan=structure['plan']
    form_types=plan.get('form_type_retargets',{})
    typed_resources={key:codec for codec,field in predefined_rebinding.XML_RESOURCE_FIELDS.items()
                     for key in plan.get(field,{})}
    predefined_rebinding.verify_xml_resource_retargets(
        typed_resources,value_proof,source_rows,after,form_types=form_types,
        other_retargets=retargeted.keys()|form_types.keys()|plan.get('form_path_retargets',{}).keys())
    calculations=structure['plan'].get('calculation_value_retargets',{})
    if calculations:
        replacements=predefined_rebinding.calculation_replacements(value_proof.get('changes',{}))
        for key,row in calculations.items():
            if key not in after or not predefined_rebinding.verify_calculation_stream_retarget(
                    source_rows({key})[key],after[key],row['owner_id'],replacements):
                raise ValueError('Missing recompiled calculation links: '+key)
    if on_projected is not None:on_projected(projected)
    if review.get('addressed') and not (changed|new|removed):
        return dict(has_changes=False,review=dict(has_changes=False,packet_ready=False,captured=False,committed=False))
    inventory={**target_records,**opaque_inventory}
    if opaque_root:inventory[root]=creation_classes[root]
    native_only_branches=opaque_relocations.keys()-set(structure['plan'].get('frozen_branch_ids',()))
    descriptor_only = renamed_ids-content_owners-positions.keys()-opaque_positions-native_only_branches-opaque_owners.keys()
    implicit = compiled_metadata.implicit_owner_forms(
        (oid for oid in descriptor_only if not contents[oid].streams and before[oid]==after[oid]),
        objects,projected,content_owners,source_descriptors)
    return assemble(request,review,objects,contents,frames,changed-implicit.keys(),new,removed,after,positions,
                    inventory,renamed_ids-implicit.keys(),implicit)


def assemble(request,review,objects,contents,frames,changed,new,removed,after,positions,inventory,renamed_ids,implicit):
    def source_version(oid,slot,field):
        supplied=request.get('_source_descriptors',{}).get(oid,{}).get(field)
        return packets.descriptor_version(frames[oid].metadata,slot,supplied)
    retained_form_verification = []
    for oid in sorted(implicit):
        entry = contents.pop(oid)
        retained_form_verification.append(
            compiled_metadata.implicit_form_proof(frames[oid].metadata, s.val(entry.docs[0][15]), entry.body))
    kept={oid:docs for oid,docs in objects.items() if oid not in removed};sources=[];verification=[];externals=[]
    written=[*sorted(changed),*sorted(new)]
    for oid in written:
        entry=contents[oid];m=entry.docs[0];local=packets.content_version(entry.body)
        original=local if oid in new else source_version(oid,7,'original')
        packets.commit_metadata(m,original,local);kept[oid]=entry.docs
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
        child_classes=metadata_context.child_groups(m)
        native_groups=(native_object_reader.stored_collections(s.Parser(entry.body.decode('utf-8-sig')).documents(),
                        native_streams.family(inventory[oid]['kind']),child_classes) if child_classes else {})
        verification.append(dict(entry.verification(),features=[s.val(v) for v in m[13][1:]],
            metadata_kind=inventory[oid]['kind'],class_id=s.val(m[2]),metadata_name=s.val(m[9]),
            position=int(s.val(m[10])),relations=s.metadata_relations(m[14]),
            **metadata_context.child_group_proof(m,native_groups)))
        if oid in renamed_ids:verification[-1]['descriptor']=s.val(m[15])
        if oid in changed and s.val(m[4])!=s.ZERO:
            verification[-1].update(parent_id=s.val(m[3]),owner_id=s.val(m[4]))
    deleted=[]
    for oid in sorted(changed|removed):
        m=frames[oid].metadata;original=source_version(oid,7,'original');local=source_version(oid,8,'local')
        row=packets.description(m,original,local)
        sources.append(dict(row,version=int(s.val(m[5])),own_version=int(s.val(m[6])),deleted=False))
        if oid in removed:deleted.append(row)
    descriptions,requested=packets.project_request(kept,written,deleted=deleted,omitted=implicit)
    root=next(oid for oid,docs in objects.items() if s.val(docs[0][3])==s.ZERO)
    version_code=native_configuration_reader.configuration_version(s.Parser(after[root].decode('utf-8-sig')).documents(),root,request['platform'])
    records=(entry.packet_record() for _,entry in sorted(contents.items()))
    fields,payload=packets.preparation_payload(packets.final_graph(objects,kept,sorted(changed|new),removed,sorted(new)),
                                                records,request.get('packet_output'))
    source_ids=changed|removed|implicit.keys()|({root} if new else set())
    fields.update(repository_metadata.source_revision_fields(objects[oid][0] for oid in source_ids))
    receipt=dict(schema=1,kind='addressed-structure-preparation' if review.get('addressed') else 'partial-structure-preparation',has_changes=True,packet_ready=True,repository_id=review['repository_id'],
        repository_version=request['repository_version'],compilation_sha256=request['review_sha256'],
        packet_sha256=packets.payload_digest(payload),diff_sha256=review['diff_sha256'],diff_file=str(Path(request['compilation_directory'])/'changes.diff'),
        position_ids=sorted(positions),relocated_ids=sorted(renamed_ids),captured=False,committed=False,reference_graph_verified=True,source_verified=True,
        compiled_cf_sha256=review['compiled_cf_sha256'])
    receipt.update(compiled_metadata.implicit_form_report(implicit))
    for field in ('replaced_paths','reoccupied_paths','renamed_paths','file_moves'):
        if review.get(field):receipt[field]=copy.deepcopy(review[field])
    if not review.get('addressed'):receipt.update(baseline_id=review['baseline_id'],source_cf_sha256=review['source_cf_sha256'])
    if review.get('supplied_form_records'):receipt['supplied_form_records']=review['supplied_form_records']
    if review.get('supplied_resource_records'):receipt['supplied_resource_records']=review['supplied_resource_records']
    external_native_donor.copy_body_report(review,receipt)
    if created_branches:=review.get('created_external_branches',review.get('created_external_tables')):
        receipt['created_external_branches']=created_branches
    if review.get('compiled_information_index_records'):
        receipt['compiled_information_index_records']=review['compiled_information_index_records']
    if review.get('supplied_external_functions'):receipt['supplied_external_functions']=copy.deepcopy(review['supplied_external_functions'])
    if not review.get('addressed') and review.get('root_resource_removals'):
        paths=review['resource_lifecycle']['removed_streams']
        versions=repository_metadata.cached_stream_versions(frames[root].metadata)
        receipt['root_resource_removals']={paths[key]['path']:versions[key]
                                          for key in review['root_resource_removals']}
    if review.get('module_removals'):receipt['module_removals']=dict(review['module_removals'])
    if review.get('vendor_support_delta'):receipt['vendor_support_delta']=copy.deepcopy(review['vendor_support_delta'])
    if review.get('standalone_exchange'):receipt['standalone_exchange']=copy.deepcopy(review['standalone_exchange'])
    if review.get('historical_resource_removals'):
        receipt['historical_resource_removals']=copy.deepcopy(review['historical_resource_removals'])
    if review.get('retained_root_resources'):receipt['retained_root_resources']=copy.deepcopy(review['retained_root_resources'])
    if review.get('retargeted_streams'):receipt['retargeted_streams']=copy.deepcopy(review['retargeted_streams'])
    if review.get('opaque_root_removals'):receipt['opaque_root_removals']=copy.deepcopy(review['opaque_root_removals'])
    if review.get('root_renames'):receipt['root_renames']=copy.deepcopy(review['root_renames'])
    if review.get('root_default_roles'):receipt['root_default_roles']=copy.deepcopy(review['root_default_roles'])
    if review.get('root_default_language'):receipt['root_default_language']=copy.deepcopy(review['root_default_language'])
    if review.get('root_properties'):receipt['root_properties']=copy.deepcopy(review['root_properties'])
    if review.get('opaque_root_reference_changes'):
        receipt['opaque_root_reference_changes']=copy.deepcopy(review['opaque_root_reference_changes'])
    if review.get('retargeted_bodies'):receipt['retargeted_bodies']=copy.deepcopy(review['retargeted_bodies'])
    if review.get('branch_content_retargets'):receipt['branch_content_retargets']=copy.deepcopy(review['branch_content_retargets'])
    if review.get('retargeted_values'):receipt['retargeted_values']=copy.deepcopy(review['retargeted_values'])
    if review.get('unavailable_source_xml'):receipt['unavailable_source_xml']=copy.deepcopy(review['unavailable_source_xml'])
    if review.get('exchange_plan_target_context'):receipt['exchange_plan_target_context']=copy.deepcopy(review['exchange_plan_target_context'])
    result = dict(**fields,has_changes=True,review=receipt,descriptions=descriptions,source_descriptions=sources,
        requested=requested,changed_ids=sorted(changed),new_ids=sorted(new),removed_ids=sorted(removed),verification=verification,externals=externals,
        version_code=version_code,version_code_resolved=True,repository=request['repository'],platform=request['platform'],repository_version=request['repository_version'])
    if retained_form_verification:result['retained_form_verification']=retained_form_verification
    return result
