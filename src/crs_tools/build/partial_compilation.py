"""Compile materialized whole files over a complete immutable CF.

This local artifact is not a repository packet or a promoted baseline. Sparse
absence never deletes data. ibcmd compiles whole selected files; structural
changes use a verified bootstrap context and preserve unselected packed rows.
"""
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.formats import cf_records
from crs_tools.exports.cf_projection import selected_export
from crs_tools.compiler.compiler_report import CompilationRejected, ExportMismatch
from crs_tools.build import ibcmd_backend, partial_records
from crs_tools.changes import partial_cf
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace import baseline_reader as baseline
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import object_changes
from crs_tools.changes import partial_form_files
from crs_tools.changes import partial_resource_files
from crs_tools.exports.configuration_inventory import projection_proofs


def plan_xml(request):return compile_xml(request,plan_only=True)


def compile_xml(request,*,plan_only=False):
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked(), ExitStack() as scratch:
        basis,data=baseline.read_with_coverage(cache.directory)
        if basis.get('kind')!='partial' or basis['baseline_id']!=request['baseline_id']:
            raise ValueError('Active partial baseline changed')
        state,cf=cache.load_state(keyed=True)
        source_stamp=partial_records.stamp(cf)
        if (state['generation'],state['cf_sha256'])!=(basis['cache_generation'],basis['cf_sha256']):
            raise ValueError('Partial baseline requires its original cache generation')
        folder=Path(basis['manifest_file']).parent;frozen=folder/'xml';working=baseline.editable_directory(basis)
        if (working/partial.MARKER).is_symlink() or (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():
            raise ValueError('Working directory belongs to another partial baseline')
        from crs_tools.changes import partial_structure
        from crs_tools.changes import root_registration_edits
        raw_snapshot=partial_resource_files.scan_inputs(data,frozen,working)
        scan_options=dict(source=cf,platform=basis['platform'])
        reader = partial_resource_files.DeclarationPass(data, frozen, working)
        ignored=partial_resource_files.empty_new_files(data,frozen,working,raw_snapshot,declaration_pass=reader,**scan_options)
        root_file=root_registration_edits.PLAN_FILE;root_edit=None
        if root_file in raw_snapshot:
            raw=frozen_bytes(working,root_file,raw_snapshot.pop(root_file))
            root_edit=root_registration_edits.read(data,cf,basis['platform'],raw)
        structure_snapshot={name:row for name,row in raw_snapshot.items() if name not in ignored}
        aliases=partial_records.confirmed_search_aliases(data,frozen,working,structure_snapshot,cf,basis['platform'])
        external_resource_donor=bool(request.get('resource_cf'))
        structure=partial_structure.discover_with_retargets(data,frozen,working,structure_snapshot,
            root_edit=root_edit,source=cf,platform=basis['platform'],declaration_pass=reader,
            unchanged_declarations=aliases,external_resource_donor=external_resource_donor)
        del reader
        if structure is not None:
            from crs_tools.build import partial_structure_compilation
            if ignored:structure['ignored_empty_files']=sorted(ignored)
            state['objects']=dict(state['objects'])
            return partial_structure_compilation.run(request,basis,state,cf,data,frozen,working,structure_snapshot,structure,plan_only=plan_only)
        structure_snapshot.pop(partial_resource_files.ROOT_RESOURCE_PLAN,None)
        if 'object_ids' in request:
            wanted=request['object_ids']
            if not isinstance(wanted,list):raise ValueError('Select partial object_ids')
            snapshot,arguments,expected,changed_files,edits=partial_records.sources(data,frozen,working,wanted,snapshot=structure_snapshot,aliases=aliases)
        else:
            wanted,snapshot=partial_records.changed_owners(data,frozen,working,snapshot=structure_snapshot,aliases=aliases)
            arguments={};expected={};changed_files=[];edits={}
            if wanted:
                fresh=partial_resource_files.scan_working(data,frozen,working,**scan_options)
                checked,arguments,expected,changed_files,edits=partial_records.sources(data,frozen,working,wanted,snapshot=fresh,aliases=aliases)
                if checked!=snapshot:raise ValueError('Partial files changed while selecting owners')
        from crs_tools.changes import reference_name_projection

        selected_changes=set(changed_files)
        originals={name:raw for name,raw in expected.items() if reference_name_projection.resource(name)
                   or name in selected_changes and reference_name_projection.accepts(name)}
        projected=reference_name_projection.project_partial(data,data,frozen,cf,expected,originals,basis['platform'])
        unprojected={name:originals[name] for name in projected}
        if unprojected:
            expected.update(projected)
            arguments={key:[(option,path,projected.get(path,raw)) for option,path,raw in routes]
                       for key,routes in arguments.items()}
        form_cf=Path(request['form_cf']).resolve() if request.get('form_cf') else None
        supplied_forms=partial_form_files.supplied_form_records(arguments) if form_cf else set()
        if form_cf and arguments and not supplied_forms:
            raise ValueError('form_cf requires existing managed-form edits')
        from crs_tools.changes import calculation_link_retention
        from crs_tools.changes import external_native_donor
        from crs_tools.exports import projected_index_export

        resource_cf=Path(request['resource_cf']).resolve() if request.get('resource_cf') else None
        supplied_resources={}
        supplied_bodies={}
        index_routes=projected_index_export.workspace_routes(data,wanted,changed_files)
        supplied_indexes=index_routes if resource_cf is not None else {}
        compiled_indexes=index_routes if resource_cf is None else {}
        resource_stamp=None
        if resource_cf is not None:
            supplied_resources=calculation_link_retention.workspace_routes(data,wanted,changed_files)
            supplied_bodies=external_native_donor.workspace_bodies(data,wanted,changed_files)
        resource_keys=supplied_resources.keys()|supplied_indexes.keys()
        if resource_cf is not None:
            supplied_keys=resource_keys|supplied_bodies.keys()
            if not supplied_keys or not supplied_keys<=arguments.keys():
                raise ValueError('resource_cf needs changed calculation data, additional indexes or external table declarations')
            resource_stamp=partial_records.stamp(resource_cf)
        supplied=supplied_forms|resource_keys|compiled_indexes.keys()|supplied_bodies.keys()
        ordinary,owners,ordinary_expected=arguments,set(wanted),expected
        if supplied:
            ordinary,owners,ordinary_expected=partial_records.ordinary_cf_inputs(data,frozen,arguments,expected,supplied)
        from crs_tools.changes import partial_role_rights
        retained=partial_role_rights.retained_edits(data,frozen,cf,arguments)
        resources=partial_records.resource_bootstrap(ordinary);metadata=partial_records.metadata_bootstrap(ordinary)
        from crs_tools.changes import owner_presentation_changes

        presentation_edits={}
        if not supplied and ordinary and set(ordinary)<=owners and all(
                len(routes)==1 and routes[0][0]=='--metadata-xml' for routes in ordinary.values()):
            presentation_edits=owner_presentation_changes.workspace_plan(data,frozen,ordinary,ordinary_expected)
            if presentation_edits:
                bodies=cf_records.read_records(cf,presentation_edits)
                if not all(owner_presentation_changes.supported(bodies[oid],edit) for oid,edit in presentation_edits.items()):
                    presentation_edits={}
        options_used={row[0] for routes in ordinary.values() for row in routes}
        compiler_name=(partial_role_rights.NATIVE_EDIT if retained else
            owner_presentation_changes.COMPILER if presentation_edits else
            'ibcmd-information-indexes' if compiled_indexes and not ordinary else
            'verified-external-body-cf' if supplied_bodies and not ordinary else
            'verified-resource-cf' if resource_keys and not ordinary else
            'verified-form-cf' if supplied_forms and not ordinary else 'ibcmd-bootstrap-resources' if resources else
            'ibcmd-bootstrap-root-resources' if 'bootstrap-root-resource' in options_used else
            'ibcmd-bootstrap-opaque-help' if options_used=={'bootstrap-opaque-help'} else
            'ibcmd-opaque-form-layout' if partial_form_files.OPAQUE_LAYOUT_OPTION in options_used else
            'ibcmd-indexed-opaque-form-module' if partial_form_files.OPAQUE_MODULE_OPTION in options_used else
            'ibcmd-overlay+form-modules' if 'cf-load-form-module' in options_used else 'ibcmd-overlay')
        result=dict(schema=1,kind='partial-compilation-plan' if plan_only else 'partial-compilation',compilation_only=True,baseline_id=basis['baseline_id'],repository_id=basis['repository_id'],
                    repository_version=basis['repository_version'],source_cf_sha256=basis['cf_sha256'],
                    cache_generation=state['generation'],platform=basis['platform'],compiler=compiler_name,object_ids=sorted(wanted),
                    changed_files=changed_files,deleted_files=sorted(set(changed_files)-expected.keys()),captured=False,committed=False,has_changes=bool(arguments))
        if unprojected:result['projected_reference_files']=projection_proofs(unprojected)
        if supplied_forms:result['supplied_form_records']=sorted(supplied_forms)
        if resource_keys:result['supplied_resource_records']=sorted(resource_keys)
        result.update(external_native_donor.body_report(supplied_bodies))
        if compiled_indexes:result['compiled_information_index_records']=sorted(compiled_indexes)
        if ignored:result['ignored_empty_files']=sorted(ignored)
        missing_modules=partial_form_files.unmaterialized_modules(data,snapshot)
        if missing_modules:result['unmaterialized_form_modules']=missing_modules
        result['source_objects']={oid:state['objects'][oid] for oid in sorted(wanted)}
        for oid,change in edits.items():
            if any(key.split('.',1)[0] in change['removed'] for key in state['objects'][oid]['externals']):
                raise ValueError('Partial inline deletion needs native stream topology preparation')
        if edits:result['inline_changes']=edits
        ordinary_edits=edits.keys()-supplied_bodies.keys()
        if ordinary_edits and not resources:result['compiler']='ibcmd-bootstrap-inline'
        state_path=cf.parent/'repository-state.json'
        result['source_state_sha256']=limits.file_digest(state_path)
        if plan_only:
            required=set(wanted)
            if data['objects'][data['root_id']]['definition'] is not None and resources:
                from crs_tools.changes import partial_home_page

                required.update(partial_home_page.native_forms(data,cf,basis['platform'],expected.get(partial_home_page.PATH)))
            for oid in wanted:
                definition=data['objects'][oid]['definition']
                if definition is not None and definition['kind'].endswith('Form'):required.add(data['objects'][oid]['parent_id'])
            result.update(snapshot_ids=sorted(required),external_snapshot_ids=sorted({data['entries'][key]['owner_id'] for key in arguments if key!=data['entries'][key]['owner_id']}),
                          routed_records=[dict(name=key,owner_id=data['entries'][key]['owner_id'],
                                              option='ibcmd-information-indexes' if key in compiled_indexes else
                                                     'verified-resource-cf' if key in resource_keys or key in supplied_bodies else row[0],path=row[1])
                                          for key,routes in sorted(arguments.items()) for row in routes])
        if plan_only or not arguments:
            if partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot:raise ValueError('Partial working files changed during planning')
            return result
        destination=partial_records.compilation_destination(request['output_directory'],cache.directory,working)
        full_source=cf
        if (request.get('minimal_cf') and not (supplied or ordinary_edits or resources or presentation_edits)
                and partial_cf.eligible(data,owners,ordinary)):
            folder_cf=Path(scratch.enter_context(TemporaryDirectory(prefix='crs-fragment-')))
            cf=folder_cf/'base.cf'
            result['fragment_records']=partial_cf.build(full_source,cf,data,state,owners,ordinary)
            before,service=cf_records.record_fingerprints(cf)
        else:
            before,service=partial_records.source_inventory(cf,data)
        old_versions=repository_cache.versions(service['versions'])
        donor_streams={};donor_versions={}
        if supplied_forms:
            routes=partial_form_files.supplied_form_routes(data,{key:arguments[key] for key in supplied_forms},expected)
            donor_streams,form_versions=partial_form_files.read_supplied_form_streams(
                cf,form_cf,data,frozen,routes,expected,before)
            donor_versions.update(form_versions)
        if supplied_resources:
            streams,versions=calculation_link_retention.read_supplied_resources(
                resource_cf,data['root_id'],supplied_resources,lambda keys:cf_records.read_records(cf,keys,expected_names=before))
            donor_streams.update(streams)
            donor_versions.update(versions)
        if supplied_indexes:
            streams,versions=projected_index_export.read_donor(
                resource_cf,data['root_id'],basis['platform'],supplied_indexes,expected)
            donor_streams.update(streams)
            donor_versions.update(versions)
        if supplied_bodies:
            bodies,versions=external_native_donor.read(resource_cf,data['root_id'],basis['platform'],set(supplied_bodies),
                state['objects'],lambda keys:cf_records.read_records(cf,keys,expected_names=before))
            donor_streams.update(bodies)
            donor_versions.update(versions)
        options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
        root_routes=partial_resource_files.root_resource_routes(data)
        commands={key:root_routes[key]['path'] for key,routes in ordinary.items()
                  if key in root_routes and any(row[0]=='--command-interface' for row in routes)}
        forms={key:path for key,routes in ordinary.items() for option,path,_ in routes if option=='--form-xml'}
        supplied_paths={path for key in supplied for _,path,_ in arguments[key]}
        modules={key:(path,path) for key,routes in ordinary.items() for option,path,_ in routes
                 if path in data['files'] and (option=='--module' or key in root_routes
                     and root_routes[key]['codec']=='Module' and path==root_routes[key]['path'])}
        original_modules=cf_records.read_records(cf,modules,expected_names=before) if modules else {}
        module_baseline={path:frozen_bytes(frozen,path,data['files'][path]) for path,_ in modules.values()}
        with ibcmd_backend.Compiler(options) as compiler:
            first_error=None;retry=None
            for attempt in range(2):
                attempt_dir=compiler.work/('retry' if attempt else 'initial');attempt_dir.mkdir()
                output=attempt_dir/'compiled.cf'
                routed=ordinary
                if retry=='root command interface':
                    routed={key:[('bootstrap-root-resource',path,raw) for _,path,raw in routes] if key in commands else routes
                            for key,routes in ordinary.items()}
                try:
                    context=None
                    regular_cf=None
                    if routed:
                        regular_cf=attempt_dir/'ordinary.cf' if supplied else output
                        if retained:
                            import uuid
                            versions={k:str(uuid.uuid5(uuid.NAMESPACE_OID,k+':'+repository_cache.digest(v)))
                                      for k,v in retained.items()}
                            partial_records.install_supplied_streams(cf,output,retained,versions,old_versions,before)
                        elif presentation_edits and not attempt:
                            owner_presentation_changes.compile_cf(compiler,data,basis['platform'],cf,regular_cf,before,presentation_edits)
                        else:
                            context=partial_records.compile_records(compiler,cf,regular_cf,basis['platform'],routed,data,owners,ordinary_expected,frozen,before,
                                                    bootstrap=bool(ordinary_edits) or resources or retry in ('metadata','form'))
                    if supplied:
                        streams,versions=donor_streams,donor_versions
                        if compiled_indexes:
                            from crs_tools.changes import projected_index_compile

                            compiled_streams,compiled_versions=projected_index_compile.compile_streams(
                                compiler,basis['platform'],data['root_id'],
                                lambda keys:cf_records.read_records(regular_cf or cf,keys),compiled_indexes,expected)
                            streams=streams|compiled_streams
                            versions=versions|compiled_versions
                        partial_records.install_supplied_streams(
                            cf,output,streams,versions,old_versions,before,compiled=regular_cf,form_records=supplied_forms)
                    root=data['root_id']
                    if root in routed and 'Configuration.xml' in changed_files:
                        from crs_tools.exports import root_prefix_projection

                        source_root=cf_records.read_records(cf,{root})[root]
                        body=cf_records.read_records(output,{root})[root]
                        try:
                            restored=root_prefix_projection.restore_xml_body(source_root,body,root,
                                basis['platform'],expected['Configuration.xml'])
                        except ValueError as error:
                            raise ExportMismatch(str(error)) from error
                        if restored!=body:
                            repaired=attempt_dir/'root-prefix.cf'
                            cf_records.replace_records(output,repaired,{root:restored},file_backed=True)
                            repaired.replace(output)
                    after,new_service=cf_records.record_fingerprints(output)
                    if set(after)!=set(before):raise ValueError('Compiler changed partial CF record inventory')
                    if modules and compiler.restore_compiled_module_info(output,original_modules,modules,module_baseline,
                            expected,basis['platform'],known_members=after.keys(),allow_default_wrapper=False):
                        after,new_service=cf_records.record_fingerprints(output)
                    output_stamp=partial_records.stamp(output)
                    changed={name for name in before if before[name]!=after[name]}
                    if changed-set(arguments)-{'versions'}:raise ValueError('Compiler changed unselected native CF records')
                    if context is None:
                        partial_records.verify_overlay_external_functions(cf,output,data,frozen,set(wanted),changed,expected)
                    new_versions=repository_cache.versions(new_service['versions'])
                    partial_cf.verify_versions(old_versions,new_versions,arguments.keys())
                    if retained:
                        partial_role_rights.verify_retained(retained,changed-{'versions'},
                            cf_records.read_records(output,set(retained)))
                        omitted=set()
                        break
                    exported=attempt_dir/'exported'
                    selected=set(wanted)|set(arguments)
                    if any(data['entries'][key]['owner_id']==root for key in arguments):selected.add(root)
                    report,missing_root=selected_export(compiler,output,exported,basis['platform'],
                                                        new_service['root'],after.keys(),selected,allow_partial=True)
                    verified_types={}
                    omitted=partial_records.verify_export(report,exported,output,after,data,set(wanted),expected,set(arguments),
                                          platform=basis['platform'],verified_types=verified_types,missing_root=missing_root)
                    if verified_types:result['verified_return_types']=verified_types
                except ValueError as error:
                    mismatch='Compiled partial owner differs from whole target file: '
                    reason=str(error)
                    if (not attempt and not ordinary_edits and not resources and ordinary
                            and reason.removeprefix(mismatch) not in supplied_paths):
                        lost_command=(reason.removeprefix(mismatch) in commands.values()
                                      or reason.removeprefix('Compiler failed to represent selected owner record: ') in commands)
                        if lost_command or (
                                isinstance(error,CompilationRejected) and 'overlay_failed' in error.codes
                                and any(key in reason for key in commands)):
                            retry='root command interface'
                        elif (reason.removeprefix(mismatch) in forms.values()
                              or reason.removeprefix('Compiler failed to represent selected owner record: ') in forms
                              or (isinstance(error,CompilationRejected) and 'overlay_failed' in error.codes
                                  and any(key in reason for key in forms))):
                            retry='form'
                        elif metadata and (isinstance(error,(CompilationRejected,ExportMismatch))
                                           or reason.startswith(mismatch)):
                            retry='metadata'
                        if retry is not None:
                            first_error=error
                            continue
                    if first_error is not None:
                        raise ValueError(str(first_error)+'; '+retry+' bootstrap also failed: '+reason) from error
                    raise
                if context is not None:result['compilation_context']=context
                if retry=='root command interface':result['compiler']='ibcmd-bootstrap-root-resources'
                elif retry=='form':result['compiler']='ibcmd-bootstrap-form'
                elif retry=='metadata':result['compiler']='ibcmd-bootstrap-metadata'
                break
            if omitted:result['omitted_empty_files']=sorted(omitted)
            if partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot or repository_cache.cf_digest(full_source)!=basis['cf_sha256']:
                raise ValueError('Partial source or working files changed during compilation')
            if partial_records.stamp(full_source)!=source_stamp or partial_records.stamp(output)!=output_stamp:raise ValueError('Partial CF changed during compilation')
            if resource_cf is not None and partial_records.stamp(resource_cf)!=resource_stamp:
                raise ValueError('resource_cf changed during partial compilation')
            # Changed inputs are verified on the exact buffer used to build the diff.
            diff_paths=set(changed_files) if changed-{'versions'} else set()
            for name in expected:
                if name in diff_paths or name not in data['files']:continue
                frozen_file(frozen,name,data['files'][name])
            partial.verify(folder,basis)
            if (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():raise ValueError('Partial working marker changed')
            result.update(has_changes=bool(changed-{'versions'}),changed_records=sorted(changed-{'versions'}),
                          preserved_records=len(before)-len(changed),compiled_cf_sha256=limits.file_digest(output))
            if not result['has_changes']:return result
            def original_bytes(name):
                if name not in data['files']:return b''
                try:return frozen_bytes(frozen,name,data['files'][name])
                except ValueError as exc:raise ValueError('Frozen partial source changed') from exc
            difference=''.join(object_changes.file_diff(original_bytes(name),expected.get(name,b''),name)
                               for name in changed_files)
            return partial_records.publish(result,output,expected,partial_resource_files.resolve(data,frozen,expected)['files'],
                           difference,destination,unprojected=unprojected)
