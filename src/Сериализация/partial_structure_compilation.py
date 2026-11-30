"""Local CF compilation for stored-object lifecycle plans.

This artifact deliberately has a distinct kind: repository graph allocation,
packet binding and baseline promotion must validate the new topology before
it can become a placement. Stock ibcmd owns all application serialization.
"""
from pathlib import Path

import bootstrap_context
import compiled_graph
import ibcmd_backend
import native_metadata as native
import native_streams
import object_changes
import partial_baseline as partial
import partial_compilation as compilation
import partial_form_files
import partial_resource_files
import partial_structure
import partial_vendor_support
import repository_cache
import resource_limits as limits
import root_registration_edits
import standalone_exchange
import xml_compare
import native_collections
import opaque_root_removals


def file_changes(data,plan):
    files=data['files'];submitted=plan['submitted_files'];renamed=plan.get('renamed_paths',{})
    origins={new:old for old,new in renamed.items()}
    changed={name for name,row in submitted.items() if name not in files or row['sha256']!=files[name]['sha256']}
    removed=set(plan['removed_ids'])
    deleted={name for name,row in files.items() if removed & set(row['owner_ids'])}
    deleted.update(renamed)
    deleted.update(origins.get(name,name) for name in plan.get('removed_resource_files',()))
    return changed,deleted-submitted.keys()


def run(request,basis,state,source,data,frozen,working,snapshot,structure,*,plan_only=False):
    plan=structure['plan'];selected=set(plan['object_ids']);new=set(plan['new_ids']);removed=set(plan['removed_ids'])
    registrations=plan.get('root_registrations');root=data['root_id']
    carried_collections=plan.get('carried_collections',{})
    opaque_positions=partial_structure.carried_position_ids(plan)
    opaque_relocations=set(plan.get('opaque_relocations',{}))
    root_streams=set(plan.get('opaque_root_streams',()))
    lifecycle=plan.get('resource_lifecycle')
    new_streams=(lifecycle or {}).get('new_streams',{})
    root_additions={key:new_streams[key] for key in root_streams&new_streams.keys()}
    new_root_modules={key:route for key,route in root_additions.items() if route['codec']=='Module'}
    root_deletions=set(plan.get('root_resource_removals',()))
    existing_root_streams=root_streams-root_additions.keys()-root_deletions
    exchange=plan.get('standalone_exchange')
    root_retargets=plan.get('opaque_root_retargets',{})
    opaque_removed=set(plan.get('opaque_root_removal_ids',()))
    opaque_root=bool(registrations or root_streams)
    declarations=selected-{root} if opaque_root else selected
    if 'object_ids' in request:
        wanted=request['object_ids']
        if not isinstance(wanted,list) or any(not isinstance(oid,str) for oid in wanted) or len(set(wanted))!=len(wanted) or set(wanted)!=selected:
            raise ValueError('Stored lifecycle selection must include its complete parent/new-object plan')
    result=dict(plan,schema=1,kind='partial-structure-compilation-plan' if plan_only else 'partial-structure-compilation',
        compilation_only=True,packet_ready=False,baseline_id=basis['baseline_id'],repository_id=basis['repository_id'],
        repository_version=basis['repository_version'],source_cf_sha256=basis['cf_sha256'],cache_generation=state['generation'],
        source_state_sha256=limits.file_digest(source.parent/'repository-state.json'),platform=basis['platform'],
        compiler='ibcmd-bootstrap-stored-lifecycle',captured=False,committed=False,has_changes=True,
        source_objects={oid:state['objects'][oid] for oid in sorted((selected-new)|removed|opaque_positions|opaque_relocations)})
    if opaque_removed:
        result['opaque_root_removals']=opaque_root_removals.prove(data,ibcmd_backend.read_records(source,opaque_removed),opaque_removed,basis['platform'])
    retired=removed|{value for row in result.get('opaque_root_removals',{}).values() for value in row['generated']}
    missing_modules=partial_form_files.unmaterialized_modules(data,snapshot,excluded=removed)
    if structure.get('ignored_empty_files'):result['ignored_empty_files']=structure['ignored_empty_files']
    if missing_modules:result['unmaterialized_form_modules']=missing_modules
    changed_files,deleted_files=file_changes(data,plan)
    if plan_only:
        external={row['owner_id'] for row in plan.get('resource_lifecycle',{}).get('removed_streams',{}).values()}
        if 'vendor_support_record' in plan or 'vendor_support_records' in plan or plan.get('vendor_support_delta',{}).get('changed'):
            external.add(data['root_id'])
        if root_streams:external.add(root)
        if exchange and exchange['key'] in data['entries'] and not exchange.get('retained'):external.add(root)
        routes={(key,name):row['owner_id'] for key,row in structure['data']['entries'].items()
            for name in row['outputs'] if name in changed_files}
        routes.update(((oid,structure['data']['objects'][oid]['definition']['path']),oid) for oid in new)
        routes.update(((key,row['path']),row['owner_id']) for key,row in new_streams.items() if row['path'] in changed_files)
        result.update(snapshot_ids=sorted((selected-new)|removed|opaque_positions|opaque_relocations),external_snapshot_ids=sorted(external),
            changed_files=sorted(changed_files),deleted_files=sorted(deleted_files),
            routed_records=[dict(name=key,owner_id=owner,path=name,option='--metadata-xml' if key==owner else 'bootstrap-resource')
                for (key,name),owner in sorted(routes.items())])
        return result
    destination=Path(request['output_directory']).resolve()
    if destination.exists() or destination.is_symlink():raise ValueError('Compilation output directory must be new')
    cache=Path(request['cache_directory']).resolve()
    for protected in (cache,working):
        if destination==protected or protected in destination.parents or destination in protected.parents:
            raise ValueError('Compilation output overlaps cache or working files')
    before,_=ibcmd_backend.record_fingerprints(source);source_stamp=compilation.stamp(source)
    if set(before)!=set(data['entries']):raise ValueError('Source CF inventory differs from partial coverage')
    expected=structure['files'];virtual=structure['data']
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(source)),
        compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options) as compiler:
        directory=compiler.work/'structure-source';candidate=compiler.work/'structure-built.cf';output=compiler.work/'compiled.cf'
        support_delta=plan.get('vendor_support_delta')
        attachments={};source_files={}
        if lifecycle and lifecycle.get('source_streams'):
            proof,path,source_files=partial_resource_files.prove_sources(dict(executable=request['executable'],platform=basis['platform'],
                compiler_timeout_seconds=request.get('compiler_timeout_seconds')),data,frozen,source,set(lifecycle['source_streams']),compiler.work)
            result['source_proof']=proof;attachments['source-proof.cf']=path
        represented={lifecycle['source_streams'][key]['path']:raw for key,raw in source_files.items()} if source_files else {}
        if (represented and not plan['owner_ids'] and not plan['new_ids'] and not plan['removed_ids'] and not plan.get('relocated_objects')
                and all(xml_compare.file_equal(name,
                    compilation.frozen_file(frozen,name,data['files'][name]).read_bytes() if name in data['files'] else represented.get(name),raw)
                    for name,raw in expected.items())):
            if (partial_resource_files.scan_working(data,frozen,working,include_root_plan=True)!=snapshot or compilation.stamp(source)!=source_stamp
                    or limits.file_digest(source)!=basis['cf_sha256']
                    or (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes()):
                raise ValueError('Unrepresented source or working files changed during no-op preparation')
            result.pop('source_proof');result['has_changes']=False;return result
        inputs=partial_structure.compilation_inputs(data,frozen,structure)
        bodies=partial_structure.compilation_bodies(data,frozen,structure)
        preserved_classes=bootstrap_context.unchanged_classes(data,frozen,structure,bodies)
        owners=declarations if lifecycle else None
        if opaque_root:
            files,result['compilation_context']=root_registration_edits.context(virtual,frozen,bodies,inputs,source,basis['platform'],
                registrations or {},preserve_classes=preserved_classes,owners=owners,
                streams=root_streams-root_deletions,added_streams=root_additions,carried_collections=carried_collections)
        else:
            files,result['compilation_context']=bootstrap_context.build_for_cf(virtual,frozen,bodies,inputs,source,basis['platform'],
                preserve_classes=preserved_classes,owners=owners,carried_collections=carried_collections,
                project_subsystems=bool(exchange))
        from export_snapshot import write_files
        write_files(directory,files,exclusive=True)
        compiler.execute('cf','bootstrap',directory,candidate,'--platform',basis['platform'],'--base-free')
        candidates,_=ibcmd_backend.record_fingerprints(candidate)
        identities={root:root} if opaque_root else {}
        for oid in declarations:
            name=virtual['objects'][oid]['definition']['path'];node=partial.metadata(directory/name,oid)
            for identity in [oid,*compiled_graph.features(dict(id=oid,node=node))]:
                if identity in identities:raise ValueError('Overlapping partial target metadata identities')
                identities[identity]=oid
        owned={name:identities[name.split('.',1)[0]] for name in candidates if name.split('.',1)[0] in identities}
        owned.update((name,root) for name in candidates.keys()&root_streams)
        if set(identities)&(data['objects'].keys()-selected):raise ValueError('Partial target feature collides with an existing stored object')
        if any(name in data['entries'] and data['entries'][name]['owner_id']!=oid for name,oid in owned.items()):
            raise ValueError('Partial target identity collides with an existing native record owner')
        if not selected<=owned.keys():raise ValueError('Stored compiler omitted a selected object body')
        # Bootstrap may omit even a supported unchanged stream (for example a
        # root command interface). Changed whole files or proven retired links
        # authorize replacement; compiler defaults never replace saved contents.
        origins={new:old for old,new in plan.get('renamed_paths',{}).items()}
        edited={origins.get(name,name) for name,raw in expected.items() if origins.get(name,name) not in data['files']
            or repository_cache.digest(raw)!=data['files'][origins.get(name,name)]['sha256']}
        preserved_bodies=compilation.unchanged_metadata(data,frozen,expected,selected-new)-set(plan['owner_ids'])
        if opaque_root and not registrations:preserved_bodies.add(root)
        wanted=(selected-preserved_bodies)|{name for name,oid in owned.items() if oid in new}
        wanted.update(root_streams)
        result['preserved_body_ids']=sorted(preserved_bodies)
        wanted.update(name for name,row in data['entries'].items() if row['owner_id'] in selected and edited & set(row['outputs']))
        wanted.update(key for name,(_,key) in compilation.partial_form_files.modules(virtual).items() if name in expected and origins.get(name,name) in edited)
        wanted.update(key for key,row in plan.get('resource_entries',{}).items()
            if edited & {origins.get(name,name) for name in row['outputs']}
            or any(plan.get('renamed_paths',{}).get(name,name) not in expected for name in data['entries'][key]['outputs']))
        import object_resources
        source_declarations={data['objects'][oid]['definition']['path']:compilation.frozen_file(frozen,
            data['objects'][oid]['definition']['path'],data['files'][data['objects'][oid]['definition']['path']]).read_bytes()
            for oid in ((declarations-new)|removed)-opaque_removed}
        records=object_resources.xml_records(source_declarations);targets=object_resources.xml_records(expected)
        resources=object_resources.plan_records(records,targets,expected,entries=data['entries'])
        retargeted=object_resources.retargeted(records,targets,data['entries'],resources['whole'],
            lambda names:ibcmd_backend.read_records(source,names),retired)
        retargeted_bodies=object_resources.retargeted_metadata(records,targets,selected-new,
            lambda names:ibcmd_backend.read_records(source,names),retired)
        import predefined_rebinding
        value_proof=predefined_rebinding.proof(records,targets,data['entries'],expected,selected-new,
            lambda names:ibcmd_backend.read_records(source,names))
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
        if exchange and exchange.get('retained'):
            if exchange['key'] in retargeted:raise ValueError('Unverified standalone layout cannot retarget native references')
            wanted.discard(exchange['key'])
        if support_delta:
            wanted.update(support_delta['changed'])
        if not wanted<=owned.keys():raise ValueError('Stored compiler omitted edited selected native records: '+', '.join(sorted(wanted-owned.keys())))
        updates=ibcmd_backend.read_records(candidate,wanted|{'root','versions'})
        root_routes=partial_resource_files.opaque_root_routes(data)
        proven_routes={**{key:root_routes[key] for key in existing_root_streams},**root_additions}
        if exchange and exchange['key'] in updates:
            key=exchange['key']
            updates[key]=standalone_exchange.install(updates[key],exchange)
        if lifecycle or existing_root_streams:
            import module_commit
            modules={key for key,route in (lifecycle or {}).get('source_streams',{}).items() if route['codec']=='Module' and key in updates}
            modules.update(key for key in existing_root_streams if root_routes[key]['codec']=='Module')
            if modules:
                saved=ibcmd_backend.read_records(source,modules)
                if any(module_commit.module_companions(saved[key])!=module_commit.module_companions(updates[key]) for key in modules):
                    raise ValueError('Compiler changed unrepresented module companions')
        if new_root_modules:partial_resource_files.verify_new_root_modules(new_root_modules,updates,expected)
        preserved_owners=preserved_classes.keys()-preserved_bodies
        service=ibcmd_backend.read_records(source,{'root','versions'}|preserved_owners|carried_collections.keys())
        preserved={}
        for oid in sorted(preserved_owners):
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            updates[oid],preserved[oid]=native_collections.preserve(service[oid],updates[oid],oid,
                data['objects'][oid]['definition']['kind'],basis['platform'],children,classes=preserved_classes[oid])
        if preserved:result['compilation_context']['native_collections']=preserved
        if carried_collections:
            carried_proof={}
            for oid,collections in carried_collections.items():
                children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
                updates[oid],carried_proof[oid]=native_collections.restore_members(service[oid],updates[oid],oid,
                    data['objects'][oid]['definition']['kind'],basis['platform'],children,collections)
            result['compilation_context']['carried_collection_proof']=carried_proof
        if registrations:
            source_root=ibcmd_backend.read_records(source,{root})[root]
            updates[root],result['root_collection_proof']=native_collections.transplant_root(source_root,updates[root],root,
                basis['platform'],root_registration_edits.children(data),root_registration_edits.replacements(registrations),
                carried=plan.get('carried_root_members'))
        stream_comparison=existing_root_streams & updates.keys()
        if exchange and exchange['key'] in updates and exchange['key'] in before:stream_comparison.add(exchange['key'])
        if stream_comparison:
            for key,raw in ibcmd_backend.read_records(source,stream_comparison).items():
                if (updates[key]==raw or exchange and key==exchange['key']
                        and standalone_exchange.contents(updates[key])==standalone_exchange.contents(raw)):
                    updates.pop(key)
        built_root=updates.pop('root')
        if built_root!=service['root'] and ibcmd_backend.root_identity(built_root)!=ibcmd_backend.root_identity(service['root']):
            raise ValueError('Stored compiler changed configuration root')
        old_versions=repository_cache.versions(service['versions']);built_versions=repository_cache.versions(updates.pop('versions'))
        deleted=set(plan['removed_records'])
        if support_delta:
            partial_vendor_support.verify_topology(virtual['vendor_support'],support_delta['removed'],candidates,built_versions)
        else:
            replacement=partial_vendor_support.submitted_replacement(data,working,plan['submitted_files'])
            partial_vendor_support.verify_replacement(data,replacement,updates,updates,removed=deleted)
        if deleted & updates.keys():raise ValueError('Deleted stored object retains compiled records')
        versions={name:value for name,value in old_versions.items() if name not in deleted}
        for name in updates:
            if name not in built_versions:raise ValueError('Stored compiler omitted record version')
            versions[name]=built_versions[name]
        updates['versions']=native.text_bytes([[native.atom(1),native.atom(len(versions))]+[
            atom for name,value in sorted(versions.items()) for atom in (native.atom(name,True),native.atom(value))]])
        after=ibcmd_backend.replace_records(source,output,updates,deleted,expected_source=before)
        reference_changes={}
        if root_retargets:
            old_links=partial_resource_files.opaque_root_references(data,lambda names:ibcmd_backend.read_records(source,names),root_retargets,basis['platform'])
            new_links=partial_resource_files.opaque_root_references(data,lambda names:ibcmd_backend.read_records(output,names),root_retargets,basis['platform'])
            reference_changes=partial_resource_files.root_reference_delta(root_retargets,
                {key:(old_links[key],new_links[key]) for key in root_retargets})
            result['opaque_root_reference_changes']=reference_changes
        if exchange:
            key=exchange['key']
            standalone_exchange.verify(ibcmd_backend.read_records(output,{key})[key],exchange)
        added=after.keys()-before.keys();missing=before.keys()-after.keys()
        changed={name for name in before.keys()&after.keys() if before[name]!=after[name]}-repository_cache.SERVICE
        if missing!=deleted or (changed|added)-owned.keys():raise ValueError('Stored compiler changed unselected CF records')
        if support_delta:
            partial_vendor_support.verify_topology(virtual['vendor_support'],support_delta['removed'],after,versions)
            partial_vendor_support.verify_transition(data,dict(bindings=virtual['vendor_support'],delta=support_delta),
                plan['submitted_files'],updates,added=added,changed=changed,removed=missing)
        exported=compiler.work/'exported'
        report=compiler.export_configuration(output,exported,basis['platform'],allow_partial=True,
            recover_standalone=bool(exchange and not exchange.get('without_export')))
        verification=dict(virtual,entries={name:dict(row) for name,row in virtual['entries'].items() if name not in deleted and name in after})
        reported={row['logical_key']:row for row in report['export']['storage']['entries']}
        for name,oid in owned.items():
            if name in after and name not in verification['entries']:
                row=reported.get(name,{})
                verification['entries'][name]=dict(owner_id=oid,status=row.get('disposition','opaque'),outputs=row.get('outputs',[]))
        routes={name for name,row in verification['entries'].items() if row['owner_id'] in selected and (name==row['owner_id'] or row['outputs'])}
        control=partial_resource_files.root_control_paths(plan)
        export_inputs={name:raw for name,raw in expected.items() if name not in control}
        if exchange and exchange.get('without_export'):
            key=exchange['key']
            verification['entries'][key].update(status='opaque',outputs=[])
            routes.discard(key);export_inputs.pop(standalone_exchange.PATH)
        elif exchange and not exchange.get('retained'):
            export_inputs[standalone_exchange.PATH]=inputs[standalone_exchange.PATH]
        omitted=compilation.verify_export(report,exported,output,after,verification,declarations,export_inputs,routes|proven_routes.keys(),
            cleared=lifecycle['removed_streams'] if lifecycle else None,selected_records=root_streams,root_routes=proven_routes)
        if omitted:result['omitted_empty_files']=sorted(omitted)
        result['new_entries']={row['logical_key']:dict(owner_id=owned[row['logical_key']],status=row['disposition'],outputs=row['outputs'])
            for row in report['export']['storage']['entries'] if row['logical_key'] in added}
        for key,route in root_additions.items():
            if route['path'] in omitted:result['new_entries'][key].update(status='supported',outputs=[route['path']])
        if plan.get('relocated_objects'):
            result['relocated_entries']={row['logical_key']:dict(owner_id=verification['entries'][row['logical_key']]['owner_id'],status=row['disposition'],outputs=row['outputs'])
                for row in report['export']['storage']['entries'] if verification['entries'][row['logical_key']]['owner_id'] in plan['relocated_objects']}
        if (partial_resource_files.scan_working(data,frozen,working,include_root_plan=True)!=snapshot or compilation.stamp(source)!=source_stamp
                or limits.file_digest(source)!=basis['cf_sha256']):
            raise ValueError('Partial source or working files changed during stored compilation')
        for name in expected:
            if name in data['files']:compilation.frozen_file(frozen,name,data['files'][name])
        for name in control:
            compilation.frozen_file(working,name,plan['submitted_files'][name])
        partial.verify(Path(basis['manifest_file']).parent,basis)
        if (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():raise ValueError('Partial working marker changed')
        if exchange and not (changed or added or missing or plan['owner_ids'] or plan.get('relocated_objects')):
            result['has_changes']=False
            return result
        changed_files=sorted(changed_files|{root_routes[key]['path'] for key in reference_changes})
        deleted_files=sorted(deleted_files)
        difference=''
        for name in sorted(set(changed_files)|set(deleted_files)):
            if name in deleted_files and plan.get('renamed_paths',{}).get(name) in expected:continue
            if registrations and name==root_registration_edits.PLAN_FILE:
                difference+=root_registration_edits.diff(registrations)
                continue
            prior=origins.get(name,name) if name not in deleted_files else name
            raw=compilation.frozen_file(frozen,prior,data['files'][prior]).read_bytes() if prior in data['files'] else represented.get(name,b'')
            target=b'' if name in deleted_files else expected[name]
            if prior!=name:difference+='diff --git before/'+prior+' after/'+name+'\nrename from '+prior+'\nrename to '+name+'\n'
            difference+=object_changes.file_diff(raw,target,name,before_name=prior)
        for key,delta in reference_changes.items():
            path=root_routes[key]['path']+' [native references]'
            difference+=object_changes.file_diff(
                ''.join(value+'\n' for value in delta['before']).encode(),
                ''.join(value+'\n' for value in delta['after']).encode(),path)
        result.update(changed_files=changed_files,deleted_files=deleted_files,changed_records=sorted(changed),
            added_records=sorted(added),removed_records=sorted(missing),preserved_records=sum(before[name]==after[name] for name in before.keys()&after.keys()))
        return compilation.publish(result,output,expected,plan['submitted_files'],difference,destination,attachments=attachments)
