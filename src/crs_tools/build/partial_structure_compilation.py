"""Local CF compilation for stored-object lifecycle plans.

This artifact deliberately has a distinct kind: repository graph allocation,
packet binding and baseline promotion must validate the new topology before
it can become a placement. Stock ibcmd owns all application serialization.
"""
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file
import tempfile
from pathlib import Path
from uuid import uuid4

from crs_tools.changes import bootstrap_context
from crs_tools.changes import calculation_link_retention
from crs_tools.metadata import compiled_graph
from crs_tools.changes import external_form_creation
from crs_tools.changes import external_native_donor
from crs_tools.formats import cf_records
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.repository import cf_versions
from crs_tools.repository.cf_versions import updated_record_versions
from crs_tools.build import ibcmd_backend
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_streams
from crs_tools.changes import object_changes
from crs_tools.exports import partial_baseline as partial
from crs_tools.build import partial_records as compilation
from crs_tools.changes import partial_exchange_content
from crs_tools.changes import partial_form_files
from crs_tools.changes import partial_resource_files
from crs_tools.changes.native_owner_paths import opaque_root_routes
from crs_tools.changes import partial_role_rights
from crs_tools.changes import partial_command_interfaces
from crs_tools.changes import object_resources
from crs_tools.changes import partial_structure
from crs_tools.changes import partial_subsystem_content
from crs_tools.exports import partial_vendor_support
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import root_registration_edits
from crs_tools.changes import standalone_exchange
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.metadata import native_collections, native_external_functions
from crs_tools.changes import opaque_help
from crs_tools.changes import opaque_indexes
from crs_tools.exports import projected_index_export
from crs_tools.changes import opaque_root_removals


def file_changes(data,plan):
    files=data['files'];submitted=plan['submitted_files'];renamed=plan.get('renamed_paths',{})
    origins=object_changes.file_origins(renamed,submitted,plan.get('replaced_paths',()))
    # A reused destination can contain the desired bytes under a different UUID.
    changed={name for name,row in submitted.items() if origins.get(name,name)!=name
             or name not in files or row['sha256']!=files[name]['sha256']}
    removed=set(plan['removed_ids'])
    deleted={name for name,row in files.items() if removed & set(row['owner_ids'])}
    deleted.update(renamed)
    # All relocated sources are already in deleted. Only stationary omissions remain.
    deleted.update(set(plan.get('removed_resource_files',()))-origins.keys())
    return changed,deleted-submitted.keys()


def omitted_outputs(entries, plan, expected):
    """Source members missing after relocation, even if all surviving bytes match."""
    moves = plan.get('renamed_paths', {})
    omitted = {}
    for key in plan.get('resource_entries', {}):
        absent = {old for old in entries[key]['outputs'] if moves.get(old, old) not in expected}
        if absent:
            omitted[key] = absent
    return omitted


def equivalent_moved_xml(frozen, old, name, row, raw):
    """Compare with the verified origin, never an old destination or opaque import."""
    return (old != name and xml_compare.xml_source_file(name)
            and xml_compare.file_equal(name, frozen_bytes(frozen, old, row), raw))


def preserved_resource_moves(data, plan, frozen, expected):
    """Prove content-preserving moves by original stream, including all companions."""

    moves = plan.get('renamed_paths', {})
    submitted = plan['submitted_files']
    def unchanged(old):
        new = moves[old]
        source, target = data['files'][old], submitted[new]
        return (source['sha256'] == target['sha256']
                or equivalent_moved_xml(frozen, old, new, source, expected[new]))

    preserved = {new: old for old, new in moves.items() if new in submitted
                 and old.endswith('.bsl') and not xml_compare.opaque_companion(old) and unchanged(old)}
    for key, target in plan.get('resource_entries', {}).items():
        entry = data['entries'][key]
        owner = entry['owner_id']
        outputs = entry['outputs']
        if (key == owner or entry.get('status') != 'supported' or target['owner_id'] != owner
                or not outputs or not all(moves.get(old) in submitted for old in outputs)):
            continue
        definition = data['objects'][owner]['definition']
        rule = native_streams.bootstrap_route({owner: definition}, key) if definition else None
        def same_member(old):
            return data['files'][old]['owner_ids'] == submitted[moves[old]]['owner_ids'] == [owner] and unchanged(old)
        if rule and object_resources.equivalent_compound_move(rule,outputs,target['outputs'],moves,same_member):
            preserved.update((moves[old], old) for old in outputs)
    return preserved


def edited_targets(files, frozen, expected, origins, carried_exports):
    """Distinguish a changed input from moving the same verified XML."""
    edited = set()
    for name, raw in expected.items():
        if name in carried_exports:
            continue
        old = origins.get(name, name)
        row = files.get(old)
        if row is not None:
            if cf_versions.digest(raw) == row['sha256']:
                continue
            if equivalent_moved_xml(frozen, old, name, row, raw):
                continue
        edited.add(name)
    return edited


def overlay_branch(compiler,source,output,platform,source_entries,structure,branch):
    data=structure['data'];files=structure['files']
    arguments={oid:[(compilation.metadata_overlay_option(data['objects'][oid]['definition']['kind']),name,files[name])]
               for oid,name in branch.items()}
    compilation.compile_records(compiler,source,output,platform,arguments,data,set(branch),files,None,source_entries)
    current,service=cf_records.record_fingerprints(output)
    if current.keys()!=source_entries.keys() or any(current[key]!=source_entries[key] for key in current.keys()-branch.keys()-{'versions'}):
        raise ValueError('Overlay changed records outside the relocated declarations')
    original=cf_records.read_records(source,{'versions'}|branch.keys())
    previous_versions=cf_versions.versions(original['versions'])
    final_versions=cf_versions.versions(service['versions'])
    if (previous_versions.keys()!=final_versions.keys() or any(previous_versions[key]!=final_versions[key]
            for key in previous_versions.keys()-branch.keys()-cf_versions.SERVICE-{''})):
        raise ValueError('Overlay changed versions outside the relocated declarations')
    final=cf_records.read_records(output,branch)
    for oid in branch:
        partial_structure.verify_relocated_body(oid,data['objects'][oid]['definition']['kind'],original[oid],final[oid],
            structure['plan']['opaque_relocations'][oid])
    return current


def bootstrap_content_branch(compiler,source,output,platform,source_entries,structure,frozen):
    branch_work=compiler.work/'branch-metadata';branch_work.mkdir()
    inputs=partial_structure.branch_bootstrap_inputs(structure,frozen,source,platform)
    bodies,files,_=inputs
    plan=structure['plan'];data=structure['data']
    updates,original,context=compilation.bootstrap_records(compiler,branch_work,source,platform,
        bodies,data,bodies,files,frozen,source_entries,inputs=inputs)
    if updates.pop('root')!=original['root']:raise ValueError('Relocated subsystem compiler changed configuration root')
    reference_targets=data['objects'].keys()|set(plan['removed_ids'])
    for oid in sorted(bodies):
        partial_structure.verify_relocated_body(oid,'Subsystem',original[oid],updates[oid],
            plan['opaque_relocations'][oid],reference_targets=reference_targets,
            retargets=plan.get('branch_content_retargets',{}).get(oid))
        if original[oid]==updates[oid]:updates.pop(oid)
    versions=updates.pop('versions')
    if not updates:
        source.replace(output)
        return source_entries,context
    updates['versions']=updated_record_versions(original['versions'],versions,updates)
    result=cf_records.replace_records(source,output,updates,expected_source=source_entries,file_backed=True)
    return result,context


def merge_external_forms(normal, forms, output):
    """Combine the two compiler outputs before shared ownership and export checks."""
    inventory, main = cf_records.record_fingerprints(normal)
    external, service = cf_records.record_fingerprints(forms)
    records = external.keys()-cf_versions.SERVICE
    if records & inventory.keys():
        raise ValueError('Ordinary and external form compilers produced the same native record')
    if cf_records.root_identity(main['root']) != cf_records.root_identity(service['root']):
        raise ValueError('Ordinary and external form compilers disagree on the configuration identity')
    versions = cf_versions.versions(main['versions'])
    external_versions = cf_versions.versions(service['versions'])
    if records & versions.keys() or not records <= external_versions.keys():
        raise ValueError('External forms have incompatible native version keys')
    versions.update((name, external_versions[name]) for name in records)
    updates = cf_records.read_records(forms, records)
    updates['versions'] = cf_versions.version_bytes(versions)
    cf_records.replace_records(normal, output, updates, expected_source=inventory, file_backed=True)


def try_relocated_form_layouts(compiler, source, output, exported, platform, previous,
                               updates, deleted, layouts, files, recover_standalone):
    wanted = {oid for oid, _, _ in layouts.values()} | {'versions'}
    original = cf_records.read_records(source, wanted, expected_names=previous)
    layouts = {key: route for key, route in layouts.items()
               if original[route[0]] == updates.get(route[0],original[route[0]])}
    if not layouts:
        return None, None, set()

    trial = {key: raw for key, raw in updates.items() if key not in layouts}
    trial['versions'] = updated_record_versions(updates['versions'],original['versions'],layouts)
    after = cf_records.replace_records(source,output,trial,deleted,expected_source=previous)
    report = compiler.export_configuration(output,exported,platform,allow_partial=True,recover_standalone=recover_standalone)
    retained = partial_form_files.verified_relocated_layouts(report,exported,layouts,files)
    if retained == layouts.keys():
        return after, report, retained
    output.unlink()
    return None, None, retained


def _verify_selection(wanted, data, plan, changed_files, deleted_files, predefined_retargets):
    """Only inferred consumers of a predefined change may be absent from the request."""
    selected = set(plan['object_ids'])
    explicit = {oid for name in changed_files for oid in plan['submitted_files'][name]['owner_ids']}
    explicit.update(oid for name in deleted_files for oid in data['files'].get(name, {}).get('owner_ids', ()))
    implicit = ({row['owner_id'] for row in predefined_retargets.values()}
                | plan.get('predefined_body_retargets', {}).keys()) - explicit
    if (not isinstance(wanted, list) or not wanted or any(not isinstance(oid, str) for oid in wanted)
            or len(set(wanted)) != len(wanted) or not selected - implicit <= set(wanted) <= selected):
        raise ValueError('Stored lifecycle selection must include its complete parent/new-object plan')


def _native_file_changes(data, frozen, structure, changed, changed_files, deleted_files, reference_changes,
                         *, origins, form_modules, form_streams):
    """Find files whose XML stayed equal while their compiled record changed."""
    plan = structure['plan']
    virtual = structure['data']
    expected = structure['files']
    retained_form_modules={row['path'][:-4]+'/Module.bsl' for row in form_streams.values()}
    bindings={name:key for key,row in virtual['entries'].items()
              if key in changed and key not in reference_changes
              for name in row['outputs'] if (name in expected or name in deleted_files) and name not in retained_form_modules}
    bindings.update((name,key) for name,(_,key) in form_modules.items() if name in changed_files and key in changed)
    bindings.update((name,key) for key in changed&data['entries'].keys()-reference_changes.keys()
                    for name in data['entries'][key]['outputs'] if name in deleted_files)

    def unchanged(name):
        old = origins.get(name, name)
        row = data['files'].get(old)
        if row is None or name not in expected:
            return False
        return (row['sha256'] == plan['submitted_files'][name]['sha256']
                or xml_compare.file_equal(name, frozen_bytes(frozen, old, row), expected[name]))

    return object_changes.native_file_changes(bindings, changed, unchanged)


def _reference_diff(structure, reference_changes, root_routes, changed):
    """Render the native changes which cannot be reviewed as ordinary XML diffs."""
    plan = structure['plan']
    virtual = structure['data']
    stationary_content = plan.get('stationary_content_retargets', {})
    stationary_types = plan.get('stationary_type_retargets', {})
    form_types = plan.get('form_type_retargets', {})
    form_paths = plan.get('form_path_retargets', {})
    resource_links = plan.get('resource_reference_retargets', {})
    native_subsystem_content = plan.get('native_subsystem_content_retargets', {})
    difference = ''
    content_retargets={**plan.get('branch_content_retargets',{}),**stationary_content}
    type_changes={virtual['objects'][oid]['definition']['path']:pairs for oid,pairs in stationary_types.items()}
    type_changes.update((row['path'],row['types']) for row in form_types.values())
    reference_diffs={virtual['objects'][oid]['definition']['path']:pairs for oid,pairs in content_retargets.items()}
    reference_diffs.update((row['path'],row['references']) for row in native_subsystem_content.values())
    for row in form_paths.values():
        reference_diffs.setdefault(row['path'],{}).update(row['references'])
    for key,row in resource_links.items():
        if key not in reference_changes:
            reference_diffs.setdefault(row['path'],{}).update(row['references'])
    for label,retargets in (('native references',reference_diffs),('native types',type_changes)):
        for path,targets in sorted(retargets.items()):
            difference+=object_changes.file_diff(
                ''.join(value+'\n' for value in sorted(targets)).encode(),
                ''.join(targets[value]+'\n' for value in sorted(targets)).encode(),path+' ['+label+']')
    for key,delta in reference_changes.items():
        path=root_routes[key]['path']+' [native references]'
        if not (delta['before'] or delta['after']) and key in changed:
            difference+=object_changes.native_file_note(path,key)
        difference+=object_changes.file_diff(
            ''.join(value+'\n' for value in delta['before']).encode(),
            ''.join(value+'\n' for value in delta['after']).encode(),path)
    return difference


def _discard_unchanged_streams(source, before, updates, existing_root_streams, data, virtual, plan, exchange):
    """Compare candidates only where a new XML name may still mean the old stream."""
    stream_comparison=existing_root_streams & updates.keys()
    # A renamed dependency can change the exported name without altering the native stream.
    stream_comparison.update(key for key,route in partial_resource_files.root_resource_routes(data).items()
                             if key in updates and route['codec']=='HomePageWorkArea')
    stream_comparison.update(key for key,_ in partial_command_interfaces.interface_routes(data,data['files'].keys())
                             if key in updates)
    projected=plan.get('projected_reference_files',{})
    stream_comparison.update(key for key in updates.keys() & before.keys() & virtual['entries'].keys()
                             if projected.keys() & set(virtual['entries'][key]['outputs']))
    if exchange and exchange['key'] in updates and exchange['key'] in before:stream_comparison.add(exchange['key'])
    if stream_comparison:
        for key,raw in cf_records.read_records(source,stream_comparison).items():
            if (updates[key]==raw or exchange and key==exchange['key']
                    and standalone_exchange.contents(updates[key])==standalone_exchange.contents(raw)):
                updates.pop(key)


def _apply_versions(updates, old_versions, built_versions, deleted):
    if deleted & updates.keys():
        raise ValueError('Deleted stored object retains compiled records')
    versions = {name: value for name, value in old_versions.items() if name not in deleted}
    for name in updates:
        if name not in built_versions:
            raise ValueError('Stored compiler omitted record version')
        versions[name] = built_versions[name]
    updates['versions'] = cf_versions.version_bytes(versions)
    return versions


def run(request,basis,state,source,data,frozen,working,snapshot,structure,*,plan_only=False):
    plan=structure['plan'];selected=set(plan['object_ids']);new=set(plan['new_ids']);removed=set(plan['removed_ids'])
    predefined_retargets=(plan.get('subkonto_value_retargets',{})|plan.get('calculation_value_retargets',{})
                          |plan.get('predefined_form_retargets',{})|plan.get('predefined_flowchart_retargets',{}))
    predefined_bodies=plan.get('predefined_body_retargets',{})
    registrations=plan.get('root_registrations',{});root=data['root_id']
    root_changes=root_registration_edits.has_edits(plan)
    default_roles=plan.get('root_default_roles')
    default_language=plan.get('root_default_language')
    text_properties=plan.get('root_properties')
    carried_collections=plan.get('carried_collections',{})
    opaque_positions=partial_structure.carried_position_ids(plan)
    opaque_relocations=set(plan.get('opaque_relocations',{}))
    branch_edits=plan.get('branch_edits',{})
    branch_content_edits=set(plan.get('branch_content_edits',()))
    stationary_content=plan.get('stationary_content_retargets',{})
    native_subsystem_content=plan.get('native_subsystem_content_retargets',{})
    stationary_types=plan.get('stationary_type_retargets',{})
    form_types=plan.get('form_type_retargets',{})
    form_paths=plan.get('form_path_retargets',{})
    form_streams={**form_types,**form_paths}
    resource_links=plan.get('resource_reference_retargets',{})
    inferred_streams={**form_streams,**resource_links}
    overlay_edits={oid:name for oid,name in branch_edits.items() if oid not in branch_content_edits}
    root_streams=set(plan.get('opaque_root_streams',()))
    lifecycle=plan.get('resource_lifecycle')
    new_streams=(lifecycle or {}).get('new_streams',{})
    root_additions={key:new_streams[key] for key in root_streams&new_streams.keys()}
    new_root_modules={key:route for key,route in root_additions.items() if route['codec']=='Module'}
    root_deletions=set(plan.get('root_resource_removals',()))
    existing_root_streams=root_streams-root_additions.keys()-root_deletions
    exchange=plan.get('standalone_exchange')
    retained_resources=plan.get('retained_root_resources',{})
    command_context=plan.get('command_interface_context',{})
    rights_context=plan.get('role_rights_context',{})
    exchange_targets=plan.get('exchange_plan_target_context',{})
    root_retargets=plan.get('opaque_root_retargets',{})
    opaque_removed=set(plan.get('opaque_root_removal_ids',()))
    opaque_root=root_changes or bool(root_streams)
    help_routes=plan.get('opaque_help_streams',{})
    help_targets=plan.get('carried_help_targets',{})
    form_modules_routes=plan.get('opaque_form_modules',{})
    template_routes=plan.get('opaque_template_streams',{})
    index_routes=plan.get('opaque_index_streams',{})
    empty_templates=plan.get('empty_template_moves',{})
    resource_owner_routes=object_resources.compiler_resource_routes(plan)
    opaque_owners=object_resources.opaque_resource_owners(plan)
    side_streams=help_routes.keys()|form_modules_routes.keys()|template_routes.keys()
    opaque_streams=side_streams|resource_owner_routes.keys()|index_routes.keys()
    removed_streams=(lifecycle or {}).get('removed_streams',{})
    help_removed=help_routes.keys()&removed_streams.keys()
    template_removed=template_routes.keys()&removed_streams.keys()
    opaque_remaining=opaque_streams-help_removed-template_removed
    help_context=None if resource_owner_routes or index_routes or exchange_targets else opaque_help.lifecycle_context(plan,root)
    declarations=selected-opaque_owners-({root} if opaque_root else set())
    changed_files,deleted_files=file_changes(data,plan)
    omitted_members=omitted_outputs(data['entries'],plan,structure['files'])
    if 'object_ids' in request:
        _verify_selection(request['object_ids'], data, plan, changed_files, deleted_files, predefined_retargets)
    result=dict(plan,schema=1,kind='partial-structure-compilation-plan' if plan_only else 'partial-structure-compilation',
        compilation_only=True,packet_ready=False,baseline_id=basis['baseline_id'],repository_id=basis['repository_id'],
        repository_version=basis['repository_version'],source_cf_sha256=basis['cf_sha256'],cache_generation=state['generation'],
        source_state_sha256=limits.file_digest(source.parent/'repository-state.json'),platform=basis['platform'],
        compiler='ibcmd-bootstrap-stored-lifecycle',captured=False,committed=False,has_changes=True,
        source_objects={oid:state['objects'][oid] for oid in sorted((selected-new)|removed|opaque_positions|opaque_relocations)})
    source_type_owners=bootstrap_context.source_type_owners(data,frozen,(declarations|branch_content_edits)-new,
                                                          source=source,platform=basis['platform'])
    if source_type_owners:result['source_type_owners']=source_type_owners
    if opaque_removed:
        result['opaque_root_removals']=opaque_root_removals.prove(data,cf_records.read_records(source,opaque_removed),opaque_removed,basis['platform'])
    retired=removed|{value for row in result.get('opaque_root_removals',{}).values() for value in row['generated']}
    missing_modules=partial_form_files.unmaterialized_modules(
        data,snapshot,excluded=removed|{row['owner_id'] for row in form_streams.values()})
    if structure.get('ignored_empty_files'):result['ignored_empty_files']=structure['ignored_empty_files']
    if missing_modules:result['unmaterialized_form_modules']=missing_modules
    form_modules=partial_form_files.modules(structure['data'])
    donor=Path(request['form_cf']).resolve() if request.get('form_cf') else None
    donor_stamp=compilation.stamp(donor) if donor is not None else None
    retained_forms={};created_forms={}
    if donor is not None:
        retained_forms=partial_form_files.stored_supplied_form_routes(data,structure)
        created_forms=partial_form_files.supplied_created_form_routes(donor,structure)
    supplied=retained_forms|created_forms
    if donor is not None:
        if not supplied:raise ValueError('form_cf requires existing managed-form edits or new managed forms in the supplied CF')
        result['supplied_form_records']=sorted(supplied)
    supplied_paths={route[name] for route in supplied.values() for name in ('path','module')}
    resource_donor=Path(request['resource_cf']).resolve() if request.get('resource_cf') else None
    resource_stamp=None
    supplied_resources={}
    supplied_bodies={}
    created_branches={}
    created_members={}
    retired_roots={}
    retired_members=set()
    native_forms={}
    native_form_bodies=set()
    native_form_streams=set()
    retained_registration_owners={}
    table_owners=set()
    created_resources={}
    changed_indexes=projected_index_export.changed_structure_routes(
        data,structure,changed_files,frozen,lambda keys:cf_records.read_records(source,keys))
    supplied_indexes=changed_indexes if resource_donor is not None else {}
    compiled_indexes=changed_indexes if resource_donor is None else {}
    resource_routes=dict(compiled_indexes)
    function_bodies={}
    function_proofs={}
    if resource_donor is not None:
        resource_stamp=compilation.stamp(resource_donor)
        supplied_bodies=external_native_donor.stored_workspace_bodies(
            data,frozen,structure,declarations-new,changed_files)
        retained_registration_owners=external_native_donor.stored_registration_owners(data,frozen,structure,supplied_bodies)
        if retained_registration_owners:
            result['retained_external_registration_ids']=sorted(retained_registration_owners)
        retired_roots,retired_members=external_native_donor.branch_removals(data['objects'],removed,supplied_bodies)
        native_forms,native_form_bodies,native_form_streams=external_native_donor.partial_existing_forms(
            data,frozen,structure,supplied_bodies)
        created_branches=external_native_donor.creations(data,structure,supplied_owners=supplied_bodies)
        created_members=external_native_donor.creation_members(structure['data']['objects'],structure['files'],created_branches,new)
        table_owners=set(created_branches.values())
        supplied_resources=calculation_link_retention.stored_workspace_routes(data,plan,changed_files&structure['files'].keys())
        created_resources=calculation_link_retention.donor_creations(resource_donor,
            calculation_link_retention.workspace_routes(structure['data'],new,structure['files'],existing=False))
        function_members=structure.get('supplied_function_members',{})
        resource_routes=supplied_resources|created_resources|supplied_indexes
        if not (resource_routes or function_members or supplied_bodies or created_branches):
            raise ValueError('resource_cf needs changed calculation data, indexes, external functions or table declarations')
        result.update(external_native_donor.body_report(supplied_bodies))
        if created_branches:result['created_external_branches']=created_branches
        if (table_owners&function_members.keys())-supplied_bodies.keys():
            raise ValueError('External function and branch edits require the complete native source body')
        if created_members.keys() & {route['owner_id'] for route in created_forms.values()}:
            raise ValueError('External table branch already supplies its managed forms through resource_cf')
        if resource_routes:result['supplied_resource_records']=sorted(resource_routes)
        if function_members:
            function_bodies=native_external_functions.read_external_function_donor(resource_donor,root,basis['platform'],function_members)
            function_proofs={oid:native_external_functions.describe_external_functions(function_bodies[oid],oid,members)
                             for oid,members in function_members.items()}
            result['supplied_external_functions']={oid:native_external_functions.external_function_signature(row)
                                                  for oid,row in function_proofs.items()}
    if compiled_indexes:result['compiled_information_index_records']=sorted(compiled_indexes)
    dependency_members=created_members.keys()|{oid for oid in supplied_bodies
        if data['objects'][oid]['definition']['kind']=='ExternalDataSource'}
    branch_dependencies=external_native_donor.dependency_owners(data,frozen,structure,dependency_members,source,basis['platform'])
    if branch_dependencies:result['external_branch_dependencies']=branch_dependencies
    compile_structure=external_native_donor.root_compilation_projection(data,frozen,structure,created_branches,created_members)
    mixed_root=compile_structure is not structure
    if mixed_root:
        carried_collections=compile_structure['plan']['carried_collections']
    projected_owners=external_native_donor.stored_projected_owner_ids(data,frozen,structure,declarations-new)-supplied_bodies.keys()
    projected_roots,projected_members=external_native_donor.branch_removals(data['objects'],removed,projected_owners)
    removed_branches=retired_roots|projected_roots
    ordered_owners=supplied_bodies.keys()|projected_owners
    withheld=ordered_owners|created_members.keys()|table_owners|native_forms.keys()|retained_registration_owners.keys()
    if mixed_root:withheld.discard(root)
    opaque_root_sources=external_native_donor.opaque_root_additions(data,created_branches)
    compiler_registrations=root_registration_edits.compiler_registrations(registrations,opaque_root_sources)
    if opaque_root_sources:withheld.discard(root)
    supplied_paths.update(route['path'] for route in resource_routes.values())
    external_forms=external_form_creation.partial_plan(data,frozen,structure,
        supplied_forms=created_members.keys()|native_forms.keys(),supplied_removals=retired_members|projected_members,
        projected_owners=projected_owners)
    form_context_owners=external_forms.keys()&projected_owners
    branch_help=external_native_donor.creation_help(structure['data']['objects'],structure['files'],created_members)
    withheld_paths=external_native_donor.compilation_paths(structure['data']['objects'],withheld-form_context_owners,
        help_routes=branch_help)
    external_form_moves=external_form_creation.form_moves(external_forms)
    new_external_forms={oid for rule in external_forms.values() for oid in rule['additions']}
    external_ids=external_forms.keys()|external_form_moves.keys()|new_external_forms
    branch_registrations={};positioned=set()
    if created_branches or removed_branches or ordered_owners:
        ordinary_branches={oid:parent for oid,parent in created_branches.items() if oid not in opaque_root_sources}
        owners=set(ordinary_branches.values())|set(removed_branches.values())|ordered_owners
        saved=cf_records.read_records(source,owners) if owners else {}
        branch_registrations=external_native_donor.register_stored_lifecycle(
            saved,basis['platform'],data,frozen,structure,ordinary_branches,removed_branches,ordered_owners)
        positioned=external_native_donor.collection_position_ids(
            saved,branch_registrations,data['objects'],basis['platform'])
        if positioned:
            result['collection_position_ids']=sorted(positioned)
            result['source_objects'].update((oid,state['objects'][oid]) for oid in positioned)
    if plan_only:
        external={row['owner_id'] for row in plan.get('resource_lifecycle',{}).get('removed_streams',{}).values()}
        external.update(row['owner_id'] for row in inferred_streams.values())
        external.update(route['owner_id'] for route in retained_forms.values())
        external.update(route['owner_id'] for route in supplied_resources.values())
        external.update(route['owner_id'] for key,route in changed_indexes.items() if key in data['entries'])
        external.update(opaque_owners)
        if 'vendor_support_record' in plan or 'vendor_support_records' in plan or plan.get('vendor_support_delta',{}).get('changed'):
            external.add(data['root_id'])
        if root_streams:external.add(root)
        if exchange and exchange['key'] in data['entries'] and not exchange.get('retained'):external.add(root)
        routes={(key,name):row['owner_id'] for key,row in structure['data']['entries'].items()
            for name in row['outputs'] if name in changed_files}
        for key, names in omitted_members.items():
            owner = data['entries'][key]['owner_id']
            if owner != key:
                external.add(owner)
                routes.update(((key, name), owner) for name in names if name in deleted_files)
        routes.update(((oid,structure['data']['objects'][oid]['definition']['path']),oid) for oid in new)
        routes.update(((key,row['path']),row['owner_id']) for key,row in new_streams.items() if row['path'] in changed_files)
        routes.update(((key,row['path']),row['owner_id']) for key,row in inferred_streams.items())
        routes.update(((oid,row['path']),oid) for oid,row in native_subsystem_content.items())
        routes.update(((key,name),owner) for name,(owner,key) in form_modules.items() if name in changed_files)
        routes.update(((key,route[name]),route['owner_id']) for key,route in created_forms.items()
                      for name in ('path','module') if route[name] in changed_files)
        routes.update(((key,route['path']),route['owner_id']) for key,route in resource_routes.items())
        for oid in created_members.keys()-created_branches.keys():
            path=structure['data']['objects'][oid]['definition']['path']
            for name in external_native_donor.compilation_paths(structure['data']['objects'],{oid})-{path}:
                if name in changed_files:
                    routes[oid+'.0',name]=oid
        routes.update(((key,name),route['owner_id']) for key,route in branch_help.items()
                      for name in route['outputs'] if name in changed_files)
        routes.update(((key,name),route['owner_id']) for key,route in help_routes.items()
                      for name in data['entries'].get(key,{}).get('outputs',()) if name in deleted_files)
        routes.update(((key,help_targets[key]),help_routes[key]['owner_id']) for key in help_removed&help_targets.keys())
        routes.update(((key,removed_streams[key]['path']),template_routes[key]['owner_id'])
                      for key in template_removed)
        routes.update(((key,route['path']),route['owner_id']) for key,route in empty_templates.items())
        routes.update(((key,route['path']),route['owner_id']) for key,route in predefined_retargets.items())
        routes.update(((oid,data['objects'][oid]['definition']['path']),oid) for oid in predefined_bodies)
        preserved_moves=preserved_resource_moves(data,plan,frozen,structure['files'])
        external.update(owner for (key,name),owner in routes.items() if key!=owner and key in data['entries']
            and preserved_moves.get(name) not in data['entries'][key]['outputs'])
        def option(key,name,owner):
            if key in supplied:return 'verified-form-cf'
            if key in compiled_indexes:return 'ibcmd-information-indexes'
            if owner in projected_owners and key==owner:return 'project-external-registrations'
            if key in resource_routes or key in function_proofs or owner in withheld:return 'verified-resource-cf'
            if key in native_subsystem_content:return 'native-subsystem-content'
            if owner in new_external_forms:return 'bootstrap-external-form'
            if owner in external_form_moves:
                if key==owner:return 'overlay-external-form-name'
                route=external_form_moves[owner]['stream']
                if route and name in route['edited_paths']:
                    return (partial_form_files.OPAQUE_LAYOUT_OPTION if route['paths'][name]==route['path']
                            else partial_form_files.OPAQUE_MODULE_OPTION)
                help_move=external_form_moves[owner]['help']
                if help_move and name in help_move['edited_paths']:return 'bootstrap-opaque-help'
                return 'preserve-resource'
            if owner in external_forms:
                return ('overlay-external-owner-and-registrations' if external_forms[owner]['properties']
                        else 'project-external-form-registrations')
            if key in command_context:return partial_command_interfaces.OPTION
            if key in help_routes:return 'bootstrap-opaque-help'
            if key in template_routes:return template_routes[key]['option']
            if key in index_routes:return opaque_indexes.OPTION
            if key in empty_templates:return 'preserve-empty-template'
            if key in form_modules_routes:
                layout=form_modules_routes[key]['path']
                if name==plan.get('renamed_paths',{}).get(layout,layout):
                    return partial_form_files.OPAQUE_LAYOUT_OPTION
                if preserved_moves.get(name) in data['entries'][key]['outputs']:
                    return 'preserve-resource'
                return partial_form_files.OPAQUE_MODULE_OPTION
            if key in branch_content_edits and branch_edits[key]==name:return 'bootstrap-relocated-metadata'
            if branch_edits.get(key)==name:
                return compilation.metadata_overlay_option(structure['data']['objects'][key]['definition']['kind'])
            if key==owner:return 'preserve-declaration' if name in plan.get('carried_exports',{}) else '--metadata-xml'
            if name in plan.get('carried_exports',{}) or (key in data['entries']
                    and preserved_moves.get(name) in data['entries'][key]['outputs']):return 'preserve-resource'
            return 'bootstrap-resource'

        required=(selected-new)|removed|opaque_positions|opaque_relocations
        required.update(source_type_owners)
        required.update(branch_dependencies)
        required.update(ordered_owners)
        required.update(positioned)
        required.update(partial_exchange_content.owner_ids(exchange_targets))
        if help_context:required.add(root)
        if branch_content_edits:required.update(partial_structure.branch_named_snapshot_ids(structure))
        from crs_tools.changes import partial_home_page

        if not any(row['path']==partial_home_page.PATH for row in retained_resources.values()):
            required.update(partial_home_page.native_forms(structure['data'],source,basis['platform'],
                structure['files'].get(partial_home_page.PATH)))
        result.update(snapshot_ids=sorted(required),external_snapshot_ids=sorted(external),
            changed_files=sorted(changed_files),deleted_files=sorted(deleted_files),
            routed_records=[dict(name=key,owner_id=owner,path=name,option=option(key,name,owner))
                for (key,name),owner in sorted(routes.items())])
        return result
    destination=compilation.compilation_destination(request['output_directory'],Path(request['cache_directory']).resolve(),working)
    before,_=compilation.source_inventory(source,data)
    source_stamp=compilation.stamp(source)
    expected=structure['files'];virtual=structure['data']
    supplied_streams={};supplied_versions={}
    if retained_forms:
        retargets={key:partial_form_files.retarget_pairs(form_types,form_paths,key) for key in retained_forms}
        supplied_streams,supplied_versions=partial_form_files.read_supplied_form_streams(
            source,donor,data,frozen,retained_forms,expected,before,retargets=retargets)
    if supplied_resources:
        streams,versions=calculation_link_retention.read_supplied_resources(
            resource_donor,root,supplied_resources,lambda keys:cf_records.read_records(source,keys,expected_names=before))
        supplied_streams.update(streams)
        supplied_versions.update(versions)
    if supplied_indexes:
        streams,versions=projected_index_export.read_donor(
            resource_donor,root,basis['platform'],supplied_indexes,expected)
        supplied_streams.update(streams)
        supplied_versions.update(versions)
    branch_root=None
    if mixed_root:branch_root=branch_registrations.pop(root)
    supplied_streams.update(branch_registrations)
    supplied_versions.update((oid,str(uuid4())) for oid in (table_owners|projected_owners)-supplied_bodies.keys())
    if supplied_bodies or created_branches:
        rows=state['objects']|{oid:virtual['objects'][oid] for oid in created_members}
        retired_records={name for name in plan['removed_records'] if data['entries'][name]['owner_id'] in retired_members}
        streams,versions=external_native_donor.read(resource_donor,root,basis['platform'],
            supplied_bodies.keys()|created_branches.keys(),rows,
            lambda keys:cf_records.read_records(source,keys,expected_names=before),
            created=created_members,created_help=branch_help,registered=branch_registrations,removed=retired_members,
            removed_records=retired_records,
            forms=native_forms,form_bodies=native_form_bodies,
            form_streams=native_form_streams-supplied.keys())
        supplied_streams.update(streams)
        supplied_versions.update(versions)
    scan_options=dict(include_root_plan=True,source=source,platform=basis['platform'])
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(source)),
        compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options) as compiler:
        directory=compiler.work/'structure-source';candidate=compiler.work/'structure-built.cf';output=compiler.work/'compiled.cf'
        support_delta=plan.get('vendor_support_delta')
        attachments={};source_files={};unavailable_sources={}
        if lifecycle and lifecycle.get('source_streams'):
            routes=lifecycle['source_streams']
            proof,path,source_files,unavailable_sources=partial_resource_files.prove_sources(dict(executable=request['executable'],platform=basis['platform'],
                compiler_timeout_seconds=request.get('compiler_timeout_seconds')),data,frozen,source,set(routes),compiler.work,target_routes=routes)
            result['source_proof']=proof
            if path is not None:attachments['source-proof.cf']=path
            if unavailable_sources:result['unavailable_source_xml']=unavailable_sources
        represented={lifecycle['source_streams'][key]['path']:raw for key,raw in source_files.items()} if source_files else {}
        if (represented and not plan['owner_ids'] and not plan['new_ids'] and not plan['removed_ids'] and not plan.get('relocated_objects')
                and all(xml_compare.file_equal(name,
                    frozen_bytes(frozen,name,data['files'][name]) if name in data['files'] else represented.get(name),raw)
                    for name,raw in expected.items())):
            if (partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot or compilation.stamp(source)!=source_stamp
                    or limits.file_digest(source)!=basis['cf_sha256']
                    or (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes()):
                raise ValueError('Unrepresented source or working files changed during no-op preparation')
            result.pop('source_proof');result['has_changes']=False;return result
        bodies=partial_structure.compilation_bodies(data,frozen,compile_structure,withheld=withheld)
        inputs=partial_structure.compilation_inputs(data,frozen,compile_structure,bodies,withheld=withheld_paths)
        preserved_classes=bootstrap_context.unchanged_classes(data,frozen,compile_structure,bodies)
        external_functions=partial_structure.external_function_context(data,frozen,compile_structure,bodies,source,basis['platform'])
        from crs_tools.changes import external_function_compile

        functions=external_function_compile.declarations(virtual,bodies-external_functions.keys()-function_proofs.keys(),expected)
        if help_context:
            result['compilation_context']=help_context
            candidate=source
            files=expected
        else:
            context_data,context_inputs,context_owners=opaque_help.reference_context(compile_structure['data'],inputs,source,basis['platform'],
                help_routes,managed_forms=form_modules_routes)
            context_data,context_inputs=native_owner_paths.compiler_resource_owners(
                context_data,context_inputs,source,basis['platform'],resource_owner_routes)
            context_owners.update(row['owner_id'] for row in resource_owner_routes.values())
            context_data,context_inputs,native_targets=partial_role_rights.compiler_owner_context(
                context_data,context_inputs,source,basis['platform'],rights_context,
                extra_targets=[*opaque_indexes.compiler_targets(index_routes),*partial_exchange_content.compiler_targets(exchange_targets)])
            context_owners.update(native_targets)
            owners=declarations|context_owners if lifecycle or command_context or rights_context or resource_owner_routes or exchange_targets else context_owners or None
            if owners is not None:owners-=withheld

            def bootstrap_inputs(exclude=frozenset()):
                submitted = context_inputs
                if exclude:
                    submitted = {name: raw for name, raw in context_inputs.items()
                                 if not exclude.intersection(plan['submitted_files'].get(name,{}).get('owner_ids',()))}
                settings = dict(
                    owners=None if owners is None else owners-exclude,
                    preserve_classes={oid: rule for oid, rule in preserved_classes.items() if oid not in exclude},
                    carried_collections={oid: rule for oid, rule in carried_collections.items()
                                         if oid not in exclude and oid not in withheld},
                    external_functions={oid:row for oid,row in (external_functions|function_proofs).items()
                                        if oid not in exclude and oid not in created_members and oid not in supplied_bodies})
                if opaque_root:
                    return root_registration_edits.context(context_data,frozen,bodies-exclude,submitted,source,basis['platform'],
                        compiler_registrations,streams=root_streams-root_deletions,added_streams=root_additions,
                        project_subsystems=bool(command_context),default_roles=default_roles,**settings)
                return bootstrap_context.build_for_cf(context_data,frozen,bodies-exclude,submitted,source,basis['platform'],
                    project_subsystems=bool(exchange or command_context),**settings)

            files,result['compilation_context']=bootstrap_inputs()
            compiler_files=external_function_compile.prune(files,functions) if functions else files
            from crs_tools.changes import form_appearance_edits

            form_bindings = {}
            staged_forms = {path for path in changed_files | set(plan.get('projected_reference_files', ()))
                            if path.endswith('/Ext/Form.xml')}
            if any(name.endswith('/Ext/Form.xml') for name in changed_files):
                form_bindings = {route['path']:key for key,route in
                    partial_form_files.stored_supplied_form_routes(data,structure).items()
                    if key not in supplied and key not in form_modules_routes}

            def compile_ordinary(inputs, directory, output):
                inputs = {name:raw for name,raw in inputs.items() if name not in supplied_paths}
                inputs, appearance = form_appearance_edits.prepare_workspace_edits(
                    compiler,basis['platform'],data,frozen,inputs,form_bindings,
                    lambda keys:cf_records.read_records(source,keys))
                write_bootstrap_source(directory,inputs,
                    form_paths=staged_forms | {edit.path for edit in appearance.values()})
                compiler.execute('cf','bootstrap',directory,output,'--platform',basis['platform'],'--base-free')
                form_appearance_edits.restore_workspace_cf(compiler,basis['platform'],output,appearance)

            if external_forms:
                write_bootstrap_source(directory,
                    {name:raw for name,raw in compiler_files.items() if name not in supplied_paths})
                mixed = bool(selected-external_ids)
                form_cf = compiler.work/'external-forms.cf' if mixed else candidate
                final_root = None
                if mixed:
                    standard_inputs, standard_context = bootstrap_inputs(external_ids)
                    if external_ids.intersection(standard_context['object_ids']):
                        raise ValueError('Ordinary compilation depends on an independently compiled external form or owner')
                    if not set(standard_context['object_ids']) <= set(result['compilation_context']['object_ids']):
                        raise ValueError('Ordinary compiler context added unverified owners')
                    standard = compiler.work/'ordinary-structure-source'
                    standard_cf = compiler.work/'ordinary-structure.cf'
                    if functions:
                        standard_inputs=external_function_compile.prune(standard_inputs,
                            {oid:row for oid,row in functions.items() if row['path'] in standard_inputs})
                    compile_ordinary(standard_inputs,standard,standard_cf)
                    final_root = cf_records.read_records(standard_cf, {root})[root]
                external_form_creation.compile_partial(
                    compiler,source,form_cf,basis['platform'],structure,compiler_files,frozen,data,external_forms,final_root=final_root,
                    supplied_form_ids={route['owner_id'] for route in created_forms.values()},
                    registered={oid:branch_registrations[oid] for oid in external_forms.keys()&projected_owners})
                if mixed:
                    merge_external_forms(standard_cf,form_cf,candidate)
            else:
                compile_ordinary(compiler_files,directory,candidate)
        if created_forms:
            streams,versions=partial_form_files.read_created_form_streams(donor,lambda names:cf_records.read_records(candidate,names),
                structure,created_forms,basis['platform'])
            supplied_streams.update(streams)
            supplied_versions.update(versions)
        if created_resources:
            streams,versions=calculation_link_retention.read_supplied_resources(
                resource_donor,root,created_resources,lambda keys:cf_records.read_records(candidate,keys),
                creation_platform=basis['platform'])
            supplied_streams.update(streams)
            supplied_versions.update(versions)
        if compiled_indexes:
            from crs_tools.changes import projected_index_compile

            streams,versions=projected_index_compile.compile_streams(compiler,basis['platform'],root,
                lambda keys:cf_records.read_records(candidate,keys-{root})|cf_records.read_records(source,{root}),
                compiled_indexes,expected)
            supplied_streams.update(streams)
            supplied_versions.update(versions)
        candidates,_=cf_records.record_fingerprints(candidate)
        identities={root:root} if opaque_root else {}
        for oid in declarations:
            name=virtual['objects'][oid]['definition']['path']
            node=xml_namespaces.parse(expected[name].decode('utf-8-sig'))[0][0] if oid in withheld else partial.metadata(directory/name,oid)
            for identity in [oid,*compiled_graph.features(dict(id=oid,node=node))]:
                if identity in identities:raise ValueError('Overlapping partial target metadata identities')
                identities[identity]=oid
        owned={name:identities[name.split('.',1)[0]] for name in candidates if name.split('.',1)[0] in identities}
        owned.update((name,root) for name in candidates.keys()&root_streams)
        owned.update((key,resource_owner_routes[key]['owner_id']) for key in candidates.keys()&resource_owner_routes.keys())
        owned.update((key,index_routes[key]['owner_id']) for key in candidates.keys()&index_routes.keys())
        owned.update((key,route['owner_id']) for key,route in supplied.items())
        owned.update((key,route['owner_id']) for key,route in resource_routes.items())
        owned.update((oid,oid) for oid in withheld)
        owned.update((name,oid) for name in supplied_streams if (oid:=name.partition('.')[0]) in created_members)
        owned.update((name,name.partition('.')[0]) for name in native_form_streams)
        if set(identities)&(data['objects'].keys()-selected):raise ValueError('Partial target feature collides with an existing stored object')
        if any(name in data['entries'] and data['entries'][name]['owner_id']!=oid for name,oid in owned.items()):
            raise ValueError('Partial target identity collides with an existing native record owner')
        if not selected-opaque_owners<=owned.keys():raise ValueError('Stored compiler omitted a selected object body')
        # Bootstrap may omit even a supported unchanged stream (for example a
        # root command interface). Changed whole files or proven retired links
        # authorize replacement; compiler defaults never replace saved contents.
        moves=plan.get('renamed_paths',{})
        origins=object_changes.file_origins(moves,expected,plan.get('replaced_paths',()))
        carried_exports=plan.get('carried_exports',{})
        edited=edited_targets(data['files'],frozen,expected,origins,carried_exports)
        preserved_bodies=compilation.unchanged_metadata(data,frozen,expected,selected-new)-set(plan['owner_ids'])
        preserved_bodies.update(opaque_owners|retained_registration_owners.keys())
        if opaque_root and not root_changes:preserved_bodies.add(root)
        wanted=(selected-preserved_bodies)|{name for name,oid in owned.items() if oid in new}
        preserved_bodies.difference_update(native_subsystem_content)
        wanted.update(root_streams)
        result['preserved_body_ids']=sorted(preserved_bodies)
        wanted.update(name for name,row in data['entries'].items() if row['owner_id'] in selected
                      and any(moves.get(path,path) in edited for path in row['outputs']))
        wanted.update(key for name,(_,key) in form_modules.items() if name in edited)
        wanted.update(omitted_members)
        wanted.update(key for key,row in plan.get('resource_entries',{}).items() if edited & set(row['outputs']))
        source_declarations={data['objects'][oid]['definition']['path']:frozen_bytes(frozen,
            data['objects'][oid]['definition']['path'],data['files'][data['objects'][oid]['definition']['path']])
            for oid in ((declarations-new)|removed)-opaque_removed}
        records=object_resources.xml_records(source_declarations);targets=object_resources.xml_records(expected)
        resources=object_resources.plan_records(records,targets,expected,entries=data['entries'])
        retargeted=object_resources.retargeted(records,targets,data['entries'],resources['whole'],
            lambda names:cf_records.read_records(source,names),retired)
        retargeted.update(object_resources.opaque_reference_retargets(plan))
        if not inferred_streams.keys()<=(retargeted.keys()|root_retargets.keys()|form_modules_routes.keys()):
            raise ValueError('Missing recompiled resource with replacement references')
        retargeted_bodies=object_resources.retargeted_metadata(records,targets,selected-new,
            lambda names:cf_records.read_records(source,names),retired)
        if not (stationary_content.keys()|stationary_types.keys())<=retargeted_bodies.keys():
            raise ValueError('Missing recompiled reference consumer body')
        from crs_tools.changes import predefined_rebinding
        value_proof=predefined_rebinding.proof(records,targets,data['entries'],expected,selected-new,
            lambda names:cf_records.read_records(source,names),platform=basis['platform'])
        predefined_rebinding.verify_retargets(value_proof,predefined_retargets,predefined_bodies)
        wanted.update(value_proof.get('bodies',{}));preserved_bodies.difference_update(value_proof.get('bodies',{}))
        wanted.update(value_proof.get('streams',{}))
        if value_proof:result['retargeted_values']=value_proof
        wanted.update(retargeted_bodies);preserved_bodies.difference_update(retargeted_bodies)
        result['preserved_body_ids']=sorted(preserved_bodies)
        wanted.update(retargeted)
        if retargeted:result['retargeted_streams']=retargeted
        if retargeted_bodies:result['retargeted_bodies']=retargeted_bodies
        if lifecycle:
            wanted.update(lifecycle['new_streams']);wanted.difference_update(lifecycle['removed_streams'])
        if retained_resources.keys()&retargeted.keys():raise ValueError('Retained root resource has changed references')
        wanted.difference_update(retained_resources)
        if exchange and exchange.get('retained'):
            if exchange['key'] in retargeted:raise ValueError('Unverified standalone layout cannot retarget native references')
            wanted.discard(exchange['key'])
        if support_delta:
            wanted.update(support_delta['changed'])
        wanted.update(opaque_remaining)
        wanted.update(supplied_resources)
        wanted.update(changed_indexes)
        wanted.difference_update(external_native_donor.unchanged_form_records(
            native_forms,native_form_bodies,native_form_streams))
        wanted.difference_update(retained_registration_owners.keys()-retargeted_bodies.keys()-value_proof.get('bodies',{}).keys())
        if not wanted<=owned.keys()|side_streams:raise ValueError('Stored compiler omitted edited selected native records: '+', '.join(sorted(wanted-owned.keys()-side_streams)))
        root_routes=opaque_root_routes(data)
        module_paths,module_baseline=object_resources.scoped_module_paths(
            data,frozen,resources,wanted,expected,root_routes=root_routes)
        if module_paths:
            original_modules=cf_records.read_records(source,module_paths,expected_names=before)
            if compiler.restore_compiled_module_info(candidate,original_modules,module_paths,module_baseline,expected,
                    basis['platform'],known_members=candidates.keys(),allow_default_wrapper=False):
                candidates,_=cf_records.record_fingerprints(candidate)
        updates=cf_records.read_records(candidate,(wanted-side_streams-supplied_streams.keys())|{'root','versions'})
        updates.update(supplied_streams)

        calculation_routes=calculation_link_retention.workspace_routes(virtual,selected,expected,existing=False)
        calculation_link_retention.restore_updates(updates,calculation_routes,
            before,lambda keys:cf_records.read_records(source,keys),files=files,
            read_compiled=lambda keys:cf_records.read_records(candidate,keys-updates.keys())|
                {key:updates[key] for key in keys&updates.keys()})
        for key,route in index_routes.items():
            opaque_indexes.verify_stream(updates[key],route['after'])
        opaque_versions={}
        if native_subsystem_content:
            original=cf_records.read_records(source,native_subsystem_content)
            for oid,route in native_subsystem_content.items():
                if oid in updates:raise ValueError('Native Subsystem Content body compiled by two routes: '+oid)
                updates[oid]=partial_subsystem_content.rebind_native(original[oid],route['references'])
                opaque_versions[oid]=str(uuid4())
                owned[oid]=oid
        if help_routes:
            if owned.keys()&help_routes.keys():raise ValueError('Help stream compiled by two routes')
            help_updates,compiled_names=opaque_help.compile_help(compiler,source,compiler.work,basis['platform'],
                data,frozen,expected,help_routes,removed=help_removed,target_paths=help_targets)
            if cf_records.root_identity(help_updates.pop('root'))!=cf_records.root_identity(updates['root']):
                raise ValueError('Help compiler changed configuration root')
            compiled_versions=cf_versions.versions(help_updates.pop('versions'))
            opaque_versions.update((key,compiled_versions[name]) for key,name in compiled_names.items())
            owned.update((key,help_routes[key]['owner_id']) for key in compiled_names)
            updates.update(help_updates)
        proven_routes={**{key:root_routes[key] for key in existing_root_streams},**root_additions}
        if exchange and exchange['key'] in updates:
            key=exchange['key']
            updates[key]=standalone_exchange.install(updates[key],exchange)
        if resource_links:
            old=cf_records.read_records(source,resource_links)
            partial_resource_files.verify_reference_retargets(resource_links,old,updates)
        if lifecycle or existing_root_streams:
            from crs_tools.formats import module_stream
            modules={key for key,route in (lifecycle or {}).get('source_streams',{}).items() if route['codec']=='Module' and key in updates}
            modules.update(key for key in existing_root_streams if root_routes[key]['codec']=='Module')
            if modules:
                saved=cf_records.read_records(source,modules)
                if any(module_stream.module_companions(saved[key])!=module_stream.module_companions(updates[key]) for key in modules):
                    raise ValueError('Compiler changed unrepresented module companions')
        if new_root_modules:partial_resource_files.verify_new_root_modules(new_root_modules,updates,expected)
        preserved_owners=preserved_classes.keys()-preserved_bodies
        service=cf_records.read_records(source,{'root','versions'}|preserved_owners|carried_collections.keys()
            |(updates.keys()&external_functions.keys()))
        preserved={}
        for oid in sorted(preserved_owners):
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            updates[oid],preserved[oid]=native_collections.preserve(service[oid],updates[oid],oid,
                data['objects'][oid]['definition']['kind'],basis['platform'],children,classes=preserved_classes[oid])
        if preserved:result['compilation_context']['native_collections']=preserved
        compilation.restore_bootstrap_external_functions(updates,service,external_functions)
        compilation.restore_bootstrap_external_functions(updates,function_bodies,
            {oid:row for oid,row in function_proofs.items() if oid not in created_members and oid not in supplied_bodies})
        function_blocks=external_function_compile.compile_declarations(compiler,basis['platform'],root,
            lambda key:cf_records.read_records(source,{key})[key],functions,lambda:object_resources.xml_records(files))
        for oid,block in function_blocks.items():
            updates[oid],_=native_external_functions.install_external_functions(updates[oid],oid,functions[oid]['members'],block)
        if carried_collections:
            carried_proof={}
            for oid,collections in carried_collections.items():
                children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
                updates[oid],carried_proof[oid]=native_collections.restore_members(service[oid],updates[oid],oid,
                    data['objects'][oid]['definition']['kind'],basis['platform'],children,collections,
                    reviewing=oid in supplied_bodies)
            result['compilation_context']['carried_collection_proof']=carried_proof
        if stationary_content or stationary_types:
            old=cf_records.read_records(source,stationary_content.keys()|stationary_types.keys())
            partial_structure.verify_stationary_content(stationary_content,old,updates,data['objects'],structure['files'])
            partial_structure.verify_stationary_types(stationary_types,old,updates)
        if root_changes:
            source_root=cf_records.read_records(source,{root})[root]
            if opaque_root_sources:
                updates[root]=root_registration_edits.install_supplied_registrations(
                    updates[root],root,basis['platform'],registrations,compiler_registrations,
                    plan.get('carried_root_members',{}),opaque_root_sources)
            explicit_roles=default_roles if default_roles and default_roles.get('explicit') else None
            property_body=None
            if explicit_roles or default_language or text_properties:
                property_body=root_registration_edits.compile_root_properties(
                    compiler,data,source_root,basis['platform'],roles=explicit_roles,language=default_language,
                    text_properties=text_properties)
            updates[root],result['root_collection_proof']=native_collections.transplant_root(source_root,updates[root],root,
                basis['platform'],root_registration_edits.children(data),root_registration_edits.replacements(registrations),
                carried=plan.get('carried_root_members'),default_roles=default_roles,default_language=default_language,
                text_properties=text_properties,property_body=property_body)
        elif root in updates and 'Configuration.xml' in expected:
            from crs_tools.exports import root_prefix_projection

            source_root=cf_records.read_records(source,{root})[root]
            root_xml = 'Configuration.xml'
            relocated = plan.get('relocated_objects')
            root_stream_edits = any(key.startswith(root+'.') for key in updates.keys()|new_streams.keys()|removed_streams.keys())
            if (relocated and root_xml in source_declarations and not root_stream_edits and not support_delta
                    and root_registration_edits.xml_renames_only(data,source_declarations[root_xml],expected[root_xml],relocated)
                    and root_registration_edits.same_native_collections(data,source_root,updates[root],basis['platform'])):
                # The root stores UUIDs. Dropping the candidate also retains its original native version.
                updates.pop(root)
                result['preserved_body_ids'] = sorted(preserved_bodies|{root})
            else:
                updates[root]=root_prefix_projection.restore_xml_body(source_root,updates[root],root,basis['platform'],
                    expected[root_xml])
        if mixed_root:
            new_root_sources={oid for oid,parent in created_branches.items() if parent==root}
            updates[root]=external_native_donor.merge_root_registrations(
                updates[root],branch_root,root,basis['platform'],new_root_sources)
        if template_routes:
            from crs_tools.changes import opaque_templates

            if owned.keys()&template_routes.keys():raise ValueError('Template stream compiled by two routes')
            templates,versions=opaque_templates.compile_templates(compiler,source,basis['platform'],data,frozen,
                template_routes,structure,updates.get(root))
            compiled_versions=cf_versions.versions(versions)
            opaque_versions.update((key,compiled_versions[key]) for key in templates)
            owned.update((key,template_routes[key]['owner_id']) for key in templates)
            updates.update(templates)
        if form_modules_routes:
            if owned.keys()&form_modules_routes.keys():raise ValueError('Form module compiled by two routes')
            retargets={key:partial_form_files.retarget_pairs(form_types,form_paths,key)
                       for key in form_modules_routes.keys()&form_streams.keys()}
            targets=partial_form_files.route_targets(form_modules_routes,expected,plan.get('renamed_paths',{}))
            compiled_modules=partial_form_files.compile_opaque_forms(compiler,source,compiler.work,basis['platform'],
                data,frozen,form_modules_routes,targets,final_data=virtual,final_root=updates.get(root),
                final_files=expected,retargets=retargets)
            versions=cf_versions.versions(compiled_modules.pop('versions'))
            opaque_versions.update((key,versions[key]) for key in compiled_modules)
            owned.update((key,form_modules_routes[key]['owner_id']) for key in compiled_modules)
            updates.update(compiled_modules)
        if form_streams:
            old=cf_records.read_records(source,form_streams)
            partial_form_files.verify_retargets(form_types,form_paths,old,updates,expected)
        _discard_unchanged_streams(source, before, updates, existing_root_streams, data, virtual, plan, exchange)
        built_root=updates.pop('root')
        if built_root!=service['root'] and cf_records.root_identity(built_root)!=cf_records.root_identity(service['root']):
            raise ValueError('Stored compiler changed configuration root')
        old_versions=cf_versions.versions(service['versions'])
        built_versions=cf_versions.versions(updates.pop('versions'))|opaque_versions|supplied_versions
        deleted=set(plan['removed_records'])
        if support_delta:
            partial_vendor_support.verify_topology(virtual['vendor_support'],support_delta['removed'],candidates,built_versions)
        else:
            replacement=partial_vendor_support.submitted_replacement(data,working,plan['submitted_files'])
            partial_vendor_support.verify_replacement(data,replacement,updates,updates,removed=deleted)
        versions = _apply_versions(updates, old_versions, built_versions, deleted)
        if branch_edits.keys()&updates.keys():raise ValueError('Relocated subsystem compiled by two routes')
        exported = compiler.work/'exported'
        recover_standalone = bool(exchange and not exchange.get('without_export'))
        after = report = None
        if not branch_edits:
            layouts = partial_form_files.relocated_layouts(data,plan,expected,updates,
                form_streams.keys()|supplied.keys()|native_form_streams)
            if layouts:
                trial_directory = tempfile.TemporaryDirectory(prefix='relocated-forms-', dir=compiler.work)
                compiler.images.callback(trial_directory.cleanup)
                trial_export = Path(trial_directory.name)/'export'
                after, report, retained = try_relocated_form_layouts(compiler,source,output,trial_export,basis['platform'],
                    before,updates,deleted,layouts,expected,recover_standalone)
                if retained:
                    for key in retained:
                        updates.pop(key)
                        versions[key] = old_versions[key]
                    updates['versions'] = updated_record_versions(updates['versions'],service['versions'],retained)
                    result['retained_relocated_form_streams'] = sorted(retained)
                if report is not None:
                    exported = trial_export
                else:
                    trial_directory.cleanup()
        structural=compiler.work/'structural.cf' if branch_edits else output
        if after is None:
            after=cf_records.replace_records(source,structural,updates,deleted,expected_source=before)
        if branch_content_edits:
            intermediate=compiler.work/'branch-final.cf' if overlay_edits else output
            after,context=bootstrap_content_branch(compiler,structural,intermediate,basis['platform'],after,structure,frozen)
            structural=intermediate
            result['branch_compilation_context']=context
            result['source_objects'].update((oid,state['objects'][oid]) for oid in set(context['object_ids'])-new)
        if overlay_edits:
            after=overlay_branch(compiler,structural,output,basis['platform'],after,structure,overlay_edits)
        owned.update((oid,oid) for oid in branch_edits)
        reference_changes={}
        if root_retargets:
            old_links=partial_resource_files.opaque_root_references(data,lambda names:cf_records.read_records(source,names),root_retargets,basis['platform'])
            new_links=partial_resource_files.opaque_root_references(data,lambda names:cf_records.read_records(output,names),root_retargets,basis['platform'])
            reference_changes=partial_resource_files.root_reference_delta(root_retargets,
                {key:(old_links[key],new_links[key]) for key in root_retargets},
                retired=object_resources.retired_identities(records,targets,retired))
            result['opaque_root_reference_changes']=reference_changes
        if exchange:
            key=exchange['key']
            standalone_exchange.verify(cf_records.read_records(output,{key})[key],exchange,version=versions.get(key))
        if retained_resources:
            partial_resource_files.verify_retained_root_resources(retained_resources,
                lambda keys:cf_records.read_records(output,keys),versions,basis['platform'])
        partial_exchange_content.verify(exchange_targets,source,output)
        added=after.keys()-before.keys();missing=before.keys()-after.keys()
        changed={name for name in before.keys()&after.keys() if before[name]!=after[name]}-cf_versions.SERVICE
        if missing!=deleted or (changed|added)-owned.keys():raise ValueError('Stored compiler changed unselected CF records')
        if support_delta:
            partial_vendor_support.verify_topology(virtual['vendor_support'],support_delta['removed'],after,versions)
            partial_vendor_support.verify_transition(data,dict(bindings=virtual['vendor_support'],delta=support_delta),
                plan['submitted_files'],updates,added=added,changed=changed,removed=missing)
        if report is None:
            report=compiler.export_configuration(output,exported,basis['platform'],allow_partial=True,
                recover_standalone=recover_standalone)
        verification=dict(virtual,entries={name:dict(row) for name,row in virtual['entries'].items() if name not in deleted and name in after})
        reported={row['logical_key']:row for row in report['export']['storage']['entries']}
        for name,oid in owned.items():
            if name in after and name not in verification['entries']:
                row=reported.get(name,{})
                verification['entries'][name]=dict(owner_id=oid,status=row.get('disposition','opaque'),outputs=row.get('outputs',[]))
        routes={name for name,row in verification['entries'].items()
                if row['owner_id'] in selected and name not in opaque_owners and (name==row['owner_id'] or row['outputs'])}
        routes.update(opaque_remaining)
        control=partial_resource_files.root_control_paths(plan)
        export_inputs={name:raw for name,raw in expected.items() if name not in control}
        for row in retained_resources.values():export_inputs.pop(row['path'])
        if exchange and exchange.get('without_export'):
            key=exchange['key']
            verification['entries'][key].update(status='opaque',outputs=[])
            routes.discard(key);export_inputs.pop(standalone_exchange.PATH)
        elif exchange and not exchange.get('retained'):
            export_inputs[standalone_exchange.PATH]=inputs[standalone_exchange.PATH]
        carried_keys=set(carried_exports.values())
        if carried_exports:
            verification['files']=virtual['files']|{name:plan['submitted_files'][name] for name in carried_exports}
        scoped_resource_owners=({row['owner_id'] for row in (*resource_owner_routes.values(),*index_routes.values(),
                                *plan.get('native_module_removal_routes',{}).values())}
                                |native_subsystem_content.keys())
        exported_help_routes={key:dict(route,path=help_targets.get(key,route['path'])) for key,route in help_routes.items()}|branch_help
        omitted=compilation.verify_export(report,exported,output,after,verification,declarations|(opaque_owners-scoped_resource_owners),export_inputs,
            routes|proven_routes.keys()|carried_keys,platform=basis['platform'],cleared=removed_streams|empty_templates,
            selected_records=root_streams|carried_keys|opaque_remaining,root_routes=proven_routes|resource_owner_routes|index_routes,help_routes=exported_help_routes,
            retained_records=retained_resources)
        for key in carried_keys:
            outputs=set(verification['entries'][key]['outputs'])
            reported_outputs=set(reported[key]['outputs'])
            if (reported_outputs|(omitted&outputs))!=outputs:
                raise ValueError('Compiler changed relocated native child file ownership: '+key)
        if omitted:result['omitted_empty_files']=sorted(omitted)
        result['new_entries']={row['logical_key']:dict(owner_id=owned[row['logical_key']],status=row['disposition'],outputs=row['outputs'])
            for row in report['export']['storage']['entries'] if row['logical_key'] in added}
        for key,route in root_additions.items():
            if route['path'] in omitted:result['new_entries'][key].update(status='supported',outputs=[route['path']])
        if plan.get('relocated_objects'):
            result['relocated_entries']={row['logical_key']:dict(owner_id=verification['entries'][row['logical_key']]['owner_id'],status=row['disposition'],outputs=row['outputs'])
                for row in report['export']['storage']['entries'] if verification['entries'][row['logical_key']]['owner_id'] in plan['relocated_objects']}
        if (partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot or compilation.stamp(source)!=source_stamp
                or limits.file_digest(source)!=basis['cf_sha256']):
            raise ValueError('Partial source or working files changed during stored compilation')
        if donor is not None and compilation.stamp(donor)!=donor_stamp:
            raise ValueError('form_cf changed during stored compilation')
        if resource_donor is not None and compilation.stamp(resource_donor)!=resource_stamp:
            raise ValueError('resource_cf changed during stored compilation')
        for name in expected:
            if name in data['files']:frozen_file(frozen,name,data['files'][name])
        for name in control:
            frozen_file(working,name,plan['submitted_files'][name])
        partial.verify(Path(basis['manifest_file']).parent,basis)
        if (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():raise ValueError('Partial working marker changed')
        if exchange and not (changed or added or missing or plan['owner_ids'] or plan.get('relocated_objects')):
            result['has_changes']=False
            return result
        native_changes = _native_file_changes(
            data, frozen, structure, changed, changed_files, deleted_files, reference_changes,
            origins=origins, form_modules=form_modules, form_streams=form_streams)
        changed_files=sorted(changed_files|native_changes.keys()|{root_routes[key]['path'] for key in reference_changes.keys()&changed})
        deleted_files=sorted(deleted_files)
        difference=''
        for name,prior,deleted in object_changes.review_paths(changed_files,deleted_files,origins,expected,native_changes,
                                                              sources=plan.get('reoccupied_paths',())):
            if root_changes and name==root_registration_edits.PLAN_FILE:
                difference+=root_registration_edits.diff(registrations,default_roles,default_language,text_properties)
                continue
            raw=b'' if prior is None else (frozen_bytes(frozen,prior,data['files'][prior])
                                          if prior in data['files'] else represented.get(name,b''))
            target=b'' if deleted else expected[name]
            object_changes.record_move(result,prior,name,raw,target)
            if name in unavailable_sources:difference+=object_changes.unavailable_source_note(name,unavailable_sources[name])
            difference+=object_changes.file_diff(raw,target,name,before_name=prior,deleted=deleted,added=prior is None)
        difference += _reference_diff(structure, reference_changes, root_routes, changed)
        for name,key in sorted(native_changes.items()):difference+=object_changes.native_file_note(name,key)
        for key,row in sorted(removed_streams.items()):
            path=row['path']
            if row.get('reason')=='explicit-module-removal' and path not in deleted_files:
                difference+=f'Delete {path} ({key}, {data["entries"][key]["version"]})\n'
                difference+='Packed native module SHA-256: '+before[key]['sha256']+'\n'
        result.update(changed_files=changed_files,deleted_files=deleted_files,changed_records=sorted(changed),
            added_records=sorted(added),removed_records=sorted(missing),preserved_records=sum(before[name]==after[name] for name in before.keys()&after.keys()))
        return compilation.publish(result,output,expected,plan['submitted_files'],difference,destination,attachments=attachments,
                                   unprojected=structure.get('unprojected_files'))
