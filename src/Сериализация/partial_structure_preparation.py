"""Bind a stored lifecycle CF to source snapshots and shared packet graph rules."""
import base64,copy,uuid
from pathlib import Path

import bootstrap_context,compiled_creation,compiled_dependencies,compiled_graph,compiled_metadata,ibcmd_backend
import common_attribute_context
import configuration_commit,configuration_export as export,external_data
import metadata_identifiers,metadata_targets,native_configuration_reader
import native_content,native_metadata as s,native_object_reader,native_references,native_streams
import packet_builder as packets,partial_baseline as partial,partial_compilation as compilation
import partial_dependencies,partial_structure,partial_resource_files,repository_cache,resource_limits as limits
import partial_vendor_support
import serialization_context as contexts
import native_collections
import opaque_root_removals
import root_registration_edits
import object_resources
import predefined_rebinding
import metadata_context
import standalone_exchange


def reviewed_structure(review,data,frozen,submitted,*,source=None):
    snapshot=partial.scan(submitted)
    proofs={name:{key:row[key] for key in ('bytes','sha256')} for name,row in review['submitted_files'].items()}
    if snapshot!=proofs:raise ValueError('Submitted stored lifecycle files changed')
    root_file=root_registration_edits.PLAN_FILE;root_edit=None
    if root_file in snapshot:
        if source is None:raise ValueError('Root collection plan requires its source CF')
        raw=compilation.frozen_file(submitted,root_file,snapshot.pop(root_file)).read_bytes()
        registrations=root_registration_edits.read(data,source,review['platform'],raw)
        if not registrations:raise ValueError('Reviewed root registration plan no longer has changes')
        root_edit=(raw,registrations)
    result=partial_structure.discover(data,frozen,submitted,snapshot,root_edit=root_edit,source=source,platform=review['platform'])
    dependent,root_retargets=partial_resource_files.retargeted_owners(data,frozen,submitted,snapshot,result,source,review['platform'])
    if root_retargets or dependent and (result is None or not dependent<=set(result['plan']['object_ids'])):
        result=partial_structure.discover(data,frozen,submitted,snapshot,additional_owners=dependent,
            root_edit=root_edit,root_retargets=root_retargets,source=source,platform=review['platform'])
    root_fields=('root_registrations','root_resource_removals','standalone_exchange','carried_root_members','opaque_root_position_ids','opaque_root_streams',
                 'opaque_root_retargets','opaque_root_removal_ids','carried_collections','opaque_relocations','root_renames')
    if (result is None or any(review.get(key)!=result['plan'].get(key) for key in root_fields)
            or any(review.get(key)!=value for key,value in result['plan'].items() if key!='kind')):
        raise ValueError('Stored lifecycle review differs from whole source/target declarations')
    lifecycle=result['plan'].get('resource_lifecycle');selected=set(review['object_ids']);new=set(review['new_ids'])
    exchange=result['plan'].get('standalone_exchange')
    inputs=partial_structure.compilation_inputs(data,frozen,result)
    bodies=partial_structure.compilation_bodies(data,frozen,result)
    preserved_classes=bootstrap_context.unchanged_classes(data,frozen,result,bodies)
    carried_collections=result['plan'].get('carried_collections')
    root_streams=set(result['plan'].get('opaque_root_streams',()))
    if root_edit or root_streams:
        root_deletions=set(result['plan'].get('root_resource_removals',()))
        additions={key:route for key,route in (lifecycle or {}).get('new_streams',{}).items() if key in root_streams}
        _,context=root_registration_edits.context(result['data'],frozen,bodies,inputs,source,review['platform'],
            result['plan'].get('root_registrations',{}),preserve_classes=preserved_classes,
            owners=selected-{data['root_id']} if lifecycle else None,
            streams=root_streams-root_deletions,added_streams=additions,carried_collections=carried_collections)
    else:
        _,context=bootstrap_context.build_for_cf(result['data'],frozen,bodies,inputs,source,review['platform'],
            preserve_classes=preserved_classes,owners=selected if lifecycle else None,carried_collections=carried_collections,
            project_subsystems=bool(exchange))
    declarations={key:value for key,value in review.get('compilation_context',{}).items()
                  if key not in ('native_collections','carried_collection_proof')}
    if context!=declarations:raise ValueError('Stored lifecycle compilation context changed')
    if result['plan'].get('resource_lifecycle',{}).get('source_streams'):
        if source is None:raise ValueError('Unrepresented source proof requires the original CF')
        partial_resource_files.validate_source_proof(review,data,frozen,source,submitted.parent)
    return result


def record(data,oid,folder):
    row=data['objects'][oid];definition=row['definition']
    if definition is None:raise ValueError('Required stored lifecycle declaration is unavailable: '+oid)
    name=definition['path'];path=compilation.frozen_file(folder,name,data['files'][name]);raw=path.read_bytes()
    node=partial.metadata(path,oid,data['files'][name]['sha256'])
    return dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,parent_id=row['parent_id'],node=node,xml=raw.decode('utf-8-sig'))


def opaque_root_links(root,frame,snapshot,before,after,streams,platform):
    """Bind changed resources to the current native stream map and payloads."""
    import external_dependencies,module_commit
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
            old=module_commit.module_companions(before[key]) if key in before else None
            new=module_commit.module_companions(after[key]) if key in after else None
            if not (old==new if old is not None and new is not None else module_commit.default_module_companions(old or new)):
                raise ValueError('Root resource module changed non-text companions')
        elif native_streams.bootstrap_route(assets,key) is None:
            raise ValueError('Unsupported structural root resource role: '+role)
    return links


def prepare(request):
    from partial_preparation import verified_artifact
    with verified_artifact(request,'partial-structure-compilation') as checked:
        review,basis,data,state,source,rows,objects,directory,version=checked
        frozen=Path(basis['baseline_directory']);structure=reviewed_structure(review,data,frozen,directory/'submitted',source=source)
        new=set(review['new_ids']);removed=set(review['removed_ids']);selected=set(review['object_ids'])
        root=state['root_id'];registrations=structure['plan'].get('root_registrations')
        root_streams=set(structure['plan'].get('opaque_root_streams',()))
        root_retargets=structure['plan'].get('opaque_root_retargets',{})
        opaque_root=bool(registrations or root_streams)
        declarations=selected-{root} if opaque_root else selected
        opaque_positions=partial_structure.carried_position_ids(structure['plan'])
        opaque_relocations=structure['plan'].get('opaque_relocations',{})
        opaque_removed=set(structure['plan'].get('opaque_root_removal_ids',()))
        opaque_proof=review.get('opaque_root_removals',{})
        if set(opaque_proof)!=opaque_removed:raise ValueError('Opaque removal proof scope changed')
        if objects.keys()!=state['objects'].keys():raise ValueError('Stored lifecycle source inventory changed; refresh partial basis')
        common_attribute_context.verify_current(review['compilation_context'],objects,root)
        if structure['plan'].get('root_renames'):
            root_registration_edits.verify_renames(data,structure['plan']['root_renames'],objects,registrations or {},
                structure['plan']['new_objects'])
        required=(set(review['compilation_context']['object_ids'])-new)|removed|opaque_positions|opaque_relocations.keys()
        for oid in required:
            if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Stored lifecycle source changed; refresh partial basis: '+oid)
        snapshots=request.get('snapshots',{})
        if not required<=snapshots.keys():raise ValueError('Missing stored lifecycle source snapshots')
        frames={}
        for oid in required:
            frame=contexts.read(dict(snapshot=snapshots[oid]),oid,context_objects=objects)
            compiled_metadata.validate_graph(frame,oid,objects,allow_bound_dependency=True);frames[oid]=frame
        prior,_=ibcmd_backend.record_fingerprints(source)
        current,_=ibcmd_backend.record_fingerprints(directory/'compiled.cf')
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
        for oid in declarations:
            definition=structure['data']['objects'][oid]['definition'];name=definition['path']
            node=partial.metadata(directory/'submitted'/name,oid,review['submitted_files'][name]['sha256'])
            target_records[oid]=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,
                parent_id=structure['data']['objects'][oid]['parent_id'],node=node,xml=structure['files'][name].decode('utf-8-sig'))
            if oid not in new:compilation.inline_changes(source_records[oid]['node'],node,allow_stored=True,allow_rename=oid in review.get('relocated_objects',{}))
        before=ibcmd_backend.read_records(source,required)
        for oid,frame in frames.items():
            if s.inflate(frame.data)!=before[oid]:raise ValueError('Stored lifecycle source body differs from current snapshot: '+oid)
        if opaque_proof:
            opaque_root_removals.verify_context(data,before,opaque_proof,objects,state,review['platform'])
        after=ibcmd_backend.read_records(directory/'compiled.cf',set(target_records)|set(review['added_records'])|set(review['changed_records'])|{root}|opaque_positions|opaque_relocations.keys())
        for oid,proof in opaque_relocations.items():
            metadata=frames[oid].metadata
            if ((s.val(metadata[9]),s.val(metadata[3]))!=(proof['name'],proof['parent_id'])
                    or dict(metadata_context.children(metadata))!=proof['children']
                    or repository_cache.digest(before[oid])!=proof['body_sha256'] or before[oid]!=after[oid]
                    or set(state['objects'][oid]['externals'])|{oid}!=set(data['objects'][oid]['entries'])):
                raise ValueError('Renamed child differs from current native snapshot: '+oid)
        root_links={}
        if registrations:
            proof=native_collections.verify_root_transplant(before[root],after[root],root,review['platform'],
                root_registration_edits.children(data),root_registration_edits.replacements(registrations),
                carried=structure['plan'].get('carried_root_members'))
            if not proof or proof!=review.get('root_collection_proof'):raise ValueError('Stored lifecycle root collection proof changed')
        elif data['objects'][root]['definition'] is None and after[root]!=before[root]:
            raise ValueError('Stored lifecycle changed the opaque configuration root')
        exchange=structure['plan'].get('standalone_exchange')
        if exchange:
            key=exchange['key']
            if key not in after:after.update(ibcmd_backend.read_records(directory/'compiled.cf',{key}))
            standalone_exchange.verify(after[key],exchange)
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
            if streams or root_deletions:before.update(ibcmd_backend.read_records(source,streams|root_deletions))
            if streams or root_deletions or additions:
                root_links=opaque_root_links(root,frames[root],snapshots[root],before,after,streams|root_deletions|additions.keys(),review['platform'])
            partial_resource_files.verify_new_root_modules({key:route for key,route in additions.items() if route['codec']=='Module'},
                after,structure['files'])
            if root_retargets and partial_resource_files.root_reference_delta(root_retargets,root_links)!=review.get('opaque_root_reference_changes'):
                raise ValueError('Opaque root reference proof changed')
        support_delta=structure['plan'].get('vendor_support_delta')
        if support_delta:
            bindings=structure['data']['vendor_support']
            version_rows=ibcmd_backend.read_records(directory/'compiled.cf',{'versions'})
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
        bodies=partial_structure.compilation_bodies(data,frozen,structure)
        preserved_classes=bootstrap_context.unchanged_classes(data,frozen,structure,bodies)
        retired=removed|{value for row in opaque_proof.values() for value in row['generated']}
        retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,
            lambda names:{name:before[name] for name in names},retired)
        if review.get('retargeted_bodies',{})!=retargeted_bodies:raise ValueError('Stored lifecycle metadata reference proof changed')
        value_proof=predefined_rebinding.proof(source_records,target_records,data['entries'],structure['files'],selected-new,
            lambda names:ibcmd_backend.read_records(source,names))
        if review.get('retargeted_values',{})!=value_proof:raise ValueError('Stored lifecycle predefined reference proof changed')
        preserved_bodies=compilation.unchanged_metadata(data,frozen,structure['files'],selected-new)-set(review['owner_ids'])-retargeted_bodies.keys()-value_proof.get('bodies',{}).keys()
        preserved={}
        for oid in sorted(preserved_classes.keys()-preserved_bodies):
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            preserved[oid]=native_collections.verify(before[oid],after[oid],oid,data['objects'][oid]['definition']['kind'],
                review['platform'],children,classes=preserved_classes[oid])
        if preserved!=review['compilation_context'].get('native_collections',{}):raise ValueError('Stored lifecycle collection preservation proof changed')
        carried_proof={}
        for oid,collections in structure['plan'].get('carried_collections',{}).items():
            children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
            _,carried_proof[oid]=native_collections.restore_members(before[oid],after[oid],oid,
                data['objects'][oid]['definition']['kind'],review['platform'],children,collections,reviewing=True)
        if carried_proof!=review['compilation_context'].get('carried_collection_proof',{}):
            raise ValueError('Stored lifecycle carried collection proof changed')
        # Read only structured companions for dependency checks. Unchanged
        # opaque/module payloads remain version references in the packet.
        source_assets=native_streams.asset_owners(source_records)
        removed_streams=review.get('resource_lifecycle',{}).get('removed_streams',{})
        for oid in declarations-new:
            roles=native_streams.roles(source_records[oid]['kind'],oid,rows[oid]['externals'],source_assets)
            needed={name for name,role in roles.items() if role in native_streams.STRUCTURED_ROLES}
            needed.update(name for name in review['changed_records'] if data['entries'][name]['owner_id']==oid and name!=oid)
            needed.update(name for name,row in removed_streams.items() if row['owner_id']==oid)
            before.update(ibcmd_backend.read_records(source,needed));after.update(ibcmd_backend.read_records(directory/'compiled.cf',needed-removed_streams.keys()))
            changed_streams={name for name in set(review['changed_records'])|removed_streams.keys() if data['entries'][name]['owner_id']==oid and name!=oid}
            if changed_streams:
                payloads=external_data.extract_many(s.decode_storage(snapshots[oid]),{oid},partial_externals=True)[oid]
                saved={row['name']:s.inflate(base64.b64decode(row['data'],validate=True)) for row in payloads['externals'] if row['name'] in changed_streams}
                if set(saved)!=changed_streams or any(saved[name]!=before[name] for name in changed_streams):
                    raise ValueError('Changed stored lifecycle streams need matching current payloads')
        binding=dict(data,entries=dict(data['entries'],**review.get('new_entries',{})))
        dto=bind_compiled(request,review,binding,state,rows,objects,frames,source_records,target_records,before,after,structure,snapshots,required,source,
            Path(basis['manifest_file']).parent,root_links=root_links)
        for name,key in [('compiled.cf','compiled_cf_sha256'),('changes.diff','diff_sha256')]:
            if limits.file_digest(directory/name)!=review[key]:raise ValueError('Stored lifecycle artifact changed during binding')
        if limits.file_digest(directory/'review.json')!=request['review_sha256'] or limits.file_digest(source)!=basis['cf_sha256']:
            raise ValueError('Stored lifecycle source changed during binding')
        return dto


def bind_compiled(request,review,data,state,rows,objects,frames,source_records,target_records,before,after,structure,snapshots,required,source,folder,*,read_source=None,ensure_declaration=None,on_projected=None,root_links=None,reorders=None):
    """Shared graph allocation/packet binding for CF-backed or addressed records."""
    new=set(review['new_ids']);removed=set(review['removed_ids']);selected=set(review['object_ids'])
    registrations=structure['plan'].get('root_registrations')
    root_streams=set(structure['plan'].get('opaque_root_streams',()))
    opaque_root=bool(registrations or root_streams)
    carried=structure['plan'].get('carried_root_members',{})
    opaque_positions=partial_structure.carried_position_ids(structure['plan'])
    opaque_relocations=structure['plan'].get('opaque_relocations',{})
    opaque_metadata_only=opaque_positions|opaque_relocations.keys()
    opaque_proof=review.get('opaque_root_removals',{})
    opaque_generated={oid:set(row['generated']) for oid,row in opaque_proof.items()}
    retired=removed|set().union(*opaque_generated.values())
    native_positions=partial_structure.carried_positions(structure['plan'])
    resources=object_resources.plan_records(source_records,target_records,structure['files'],entries=data['entries'])
    def source_rows(names):
        missing=set(names)-before.keys()
        extra=(read_source(missing) if read_source is not None else ibcmd_backend.read_records(source,missing)) if missing else {}
        return {name:before[name] if name in before else extra[name] for name in names}
    # The binding inventory also contains new streams. Only the original
    # owner descriptor can establish that a submitted stream has old links.
    existing_resources={name for name in resources['whole'] & data['entries'].keys()
        if name in rows.get(data['entries'][name]['owner_id'],{}).get('externals',{})}
    retargeted=object_resources.retargeted(source_records,target_records,data['entries'],existing_resources,source_rows,retired)
    if review.get('retargeted_streams',{})!=retargeted:raise ValueError('Stored lifecycle resource reference proof changed')
    retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,source_rows,retired)
    if review.get('retargeted_bodies',{})!=retargeted_bodies:raise ValueError('Stored lifecycle metadata reference proof changed')
    value_proof=predefined_rebinding.proof(source_records,target_records,data['entries'],structure['files'],selected-new,source_rows)
    if review.get('retargeted_values',{})!=value_proof:raise ValueError('Stored lifecycle predefined reference proof changed')
    root=state['root_id']
    source_index=compiled_graph.TypeIndex(source_records,before,request['platform'],context=objects,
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
    checked_identities=required|native_positions.keys() if selected-{root} else required
    for raw in source_rows(checked_identities).values():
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
    target_index=compiled_graph.TypeIndex(target_records,after,request['platform'],context=projected,native_group_root=native_group_root)
    import common_form_attributes
    attributes={oid for oid in selected-new-removed if target_records.get(oid,{}).get('kind')=='CommonAttribute'}
    availability=common_form_attributes.changed_rules(before,after,attributes)
    watchers=common_form_attributes.retained_watchers(objects,availability,removed)
    if watchers:
        retained={name:after[name] for name in watchers.keys() & after.keys()}
        for stream in watchers:
            oid=stream.partition('.')[0]
            if rows.get(oid)!=state['objects'].get(oid):
                raise ValueError('Dependent form version differs from partial source: '+oid)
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
    changed=content_owners|renamed_ids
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
            docs[0][14],_=partial_dependencies.reconcile_opaque_root_links(data,state,objects,rows,root,after[root],
                root_links,source,folder/'xml',projected=projected,opaque_generated=opaque_generated)
        entry=native_content.compiled_stream_updates(docs,frames[root].saved,after[root],root,streams)
        contents[root]=entry;projected[root]=entry.docs;relations[root]=entry.docs[0][14]
    for oid in selected:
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
    for oid in changed|new:
        if opaque_root and oid==root:continue
        if oid in opaque_metadata_only:
            if (oid in content_owners|new or oid in renamed_ids and oid not in opaque_relocations
                    or oid in opaque_positions and positions.get(oid)!=native_positions[oid][1]
                    or before[oid]!=after[oid]):
                raise ValueError('Carried member may only change verified descriptor or position: '+oid)
            docs=copy.deepcopy(projected[oid])
            entry=native_content.compiled_stream_updates(docs,frames[oid].saved,after[oid],oid,{})
            entry.docs[0][15]=copy.deepcopy(projected[oid][0][15])
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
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
            docs=copy.deepcopy(projected[oid]);contents[oid]=native_content.compiled_stream_updates(docs,frames[oid].saved,after[oid],oid,streams)
            contents[oid].docs[0][9]=copy.deepcopy(projected[oid][0][9]);contents[oid].docs[0][15]=copy.deepcopy(projected[oid][0][15])
        entry=contents[oid];entry.docs[0][10]=projected[oid][0][10];entry.docs[0][12]=copy.deepcopy(projected[oid][0][12])
        change=dict(object_id=oid,kind=export.runtime_kind(row,target_records),_record=row,object_xml=row['xml'])
        if oid in reorders:
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
        elif oid in positions and oid not in content_owners|renamed_ids|new:
            # A sibling's position changes its protocol descriptor only.
            # Keep its verified source relations without recompiling assets;
            # deletion watchers below still inspect retained native references.
            if before[oid]!=after[oid] or streams:raise ValueError('Position-only stored object has content changes')
            entry.docs[0][14]=copy.deepcopy(frames[oid].metadata[14])
        elif change['kind'].endswith('Form'):
            form_path=str(Path(row['path']).with_suffix('')).replace('\\','/')+'/Ext/Form.xml'
            change['form_xml']=(structure['files'][form_path].decode('utf-8-sig') if form_path in structure['files']
                else request.get('_form_context',{})[oid])
            if oid in new:entry=compiled_creation.finalize(options,change,entry);contents[oid]=entry
            else:
                owner=next(identity for identity in reader.targets.targets if identity.object_id==row['parent_id'])
                kind='CommonForm' if change['kind']=='CommonForm' else change['kind'][:-4]
                compiled_metadata.validate_form_interface(change['form_xml'],s.Parser(reader.load(owner).body.decode('utf-8-sig')).documents()[0],kind,after[oid+'.0'],options,parent=row['parent_id'])
                import metadata_references
                entry.docs[0][14]=metadata_references.form_relations(change['form_xml'],options,row['parent_id'],s.metadata_relations(frames[oid].metadata[14]),before[oid+'.0'],s.decode_storage(snapshots[oid]),target_raw=after[oid+'.0'])
        else:
            previous=None if oid in new else s.metadata_relations(frames[oid].metadata[14])
            entry.docs[0][14]=compiled_dependencies.reconcile(options,change,after[oid],after,previous,
                None if oid in new else before[oid],None if oid in new else before)
        relations[oid]=entry.docs[0][14];projected[oid]=entry.docs
    for oid in bound & removed:
        compiled_metadata.verify_deleted_binding(oid,frames[oid].metadata,projected,changed,removed)
    for oid in bound-removed:
        compiled_name=target_index.facts(oid).name if oid in renamed_ids and oid not in opaque_relocations else None
        compiled_metadata.verify_retained_binding(oid,frames[oid].metadata,projected,
                                                  target_name=compiled_name,target_position=positions.get(oid))
    deleted=set(retired)
    for oid in changed-new-opaque_metadata_only:
        if opaque_root and oid==root:continue
        missing=set(source_index.facts(oid).features)-set(target_index.facts(oid).features)
        deleted.update(missing)
        for feature,values in compiled_dependencies.generated_owners(source_records[oid]).items():
            if feature in missing:deleted.update(values)
    for oid in removed:
        deleted.update(s.val(value) for value in objects[oid][0][13][1:])
        if oid in source_records:deleted.update(compiled_graph.generated(source_records[oid]))
    if deleted:
        # Existing watcher reads and protocol graph checks are shared with
        # inline deletions; removed owners themselves must not be scanned.
        partial_dependencies.check_inline_deletions(source,data,state,rows,
            {oid:docs for oid,docs in objects.items() if oid not in removed},after,relations,changed,deleted,
            folder,affected=changed|removed,read_source=read_source,ensure_declaration=ensure_declaration,
            target_owners=native_streams.assets(target_index),verify_all_bodies=bool(opaque_proof))
        for oid,entry in contents.items():
            if deleted & s.metadata_relations(entry.docs[0][14]).keys():raise ValueError('Final stored lifecycle graph references deleted metadata')
    predefined_rebinding.check_retained(value_proof,objects,after,source_rows,removed=removed,rows=rows,state=state)
    if on_projected is not None:on_projected(projected)
    if review.get('addressed') and not (changed|new|removed):
        return dict(has_changes=False,review=dict(has_changes=False,packet_ready=False,captured=False,committed=False))
    inventory={**target_records,**opaque_inventory}
    if opaque_root:inventory[root]=creation_classes[root]
    return assemble(request,review,objects,contents,frames,changed,new,removed,after,positions,inventory,renamed_ids)


def assemble(request,review,objects,contents,frames,changed,new,removed,after,positions,inventory,renamed_ids):
    def source_version(oid,slot,field):
        supplied=request.get('_source_descriptors',{}).get(oid,{}).get(field)
        return packets.descriptor_version(frames[oid].metadata,slot,supplied)
    kept={oid:docs for oid,docs in objects.items() if oid not in removed};descriptions=[];sources=[];verification=[];externals=[]
    for oid in [*sorted(changed),*sorted(new)]:
        entry=contents[oid];m=entry.docs[0];local=packets.content_version(entry.body)
        original=local if oid in new else source_version(oid,7,'original')
        packets.commit_metadata(m,original,local);kept[oid]=entry.docs
        descriptions.append(packets.description(m,original,local));externals.extend(dict(object_id=oid,**row) for row in entry.externals)
        child_classes=metadata_context.child_groups(m)
        native_groups=(native_object_reader.stored_collections(s.Parser(entry.body.decode('utf-8-sig')).documents(),
                        native_streams.family(inventory[oid]['kind']),child_classes) if child_classes else {})
        verification.append(dict(id=oid,body_sha256=repository_cache.digest(entry.body),features=[s.val(v) for v in m[13][1:]],
            metadata_kind=inventory[oid]['kind'],class_id=s.val(m[2]),metadata_name=s.val(m[9]),
            position=int(s.val(m[10])),relations=s.metadata_relations(m[14]),
            streams=native_content.stream_proof(entry.externals,after),**metadata_context.child_group_proof(m,native_groups)))
        if oid in renamed_ids:verification[-1]['descriptor']=s.val(m[15])
        if oid in changed and s.val(m[4])!=s.ZERO:
            verification[-1].update(parent_id=s.val(m[3]),owner_id=s.val(m[4]))
    requested=[];changed_descriptions={row['id']:row for row in descriptions}
    for oid,docs in kept.items():
        if oid in changed_descriptions:requested.append(changed_descriptions[oid]);continue
        header,original,local=packets.retained_header(docs[0])
        kept[oid]=[header,*docs[1:]]
        requested.append(packets.description(header,original,local))
    for oid in sorted(changed|removed):
        m=frames[oid].metadata;original=source_version(oid,7,'original');local=source_version(oid,8,'local')
        row=packets.description(m,original,local);row.update(version=int(s.val(m[5])),own_version=int(s.val(m[6])),deleted=False);sources.append(row)
        if oid in removed:requested.append(packets.description(m,original,local))
    payload=packets.assemble(configuration_commit.final_graph(objects,kept,sorted(changed|new),removed,sorted(new)),[
        packets.ObjectRecord(oid,s.text_bytes(entry.docs),s.compress(entry.body),entry.streams) for oid,entry in sorted(contents.items())])
    if len(payload)>limits.get('packet_bytes'):raise ValueError('Stored lifecycle packet exceeds packet_bytes')
    root=next(oid for oid,docs in objects.items() if s.val(docs[0][3])==s.ZERO)
    version_code=native_configuration_reader.configuration_version(s.Parser(after[root].decode('utf-8-sig')).documents(),root,request['platform'])
    receipt=dict(schema=1,kind='addressed-structure-preparation' if review.get('addressed') else 'partial-structure-preparation',has_changes=True,packet_ready=True,repository_id=review['repository_id'],
        repository_version=request['repository_version'],compilation_sha256=request['review_sha256'],
        packet_sha256=repository_cache.digest(payload),diff_sha256=review['diff_sha256'],diff_file=str(Path(request['compilation_directory'])/'changes.diff'),
        position_ids=sorted(positions),relocated_ids=sorted(renamed_ids),captured=False,committed=False,reference_graph_verified=True,source_verified=True,
        compiled_cf_sha256=review['compiled_cf_sha256'])
    if not review.get('addressed'):receipt.update(baseline_id=review['baseline_id'],source_cf_sha256=review['source_cf_sha256'])
    if review.get('vendor_support_delta'):receipt['vendor_support_delta']=copy.deepcopy(review['vendor_support_delta'])
    if review.get('standalone_exchange'):receipt['standalone_exchange']=copy.deepcopy(review['standalone_exchange'])
    if review.get('retargeted_streams'):receipt['retargeted_streams']=copy.deepcopy(review['retargeted_streams'])
    if review.get('opaque_root_removals'):receipt['opaque_root_removals']=copy.deepcopy(review['opaque_root_removals'])
    if review.get('root_renames'):receipt['root_renames']=copy.deepcopy(review['root_renames'])
    if review.get('opaque_root_reference_changes'):
        receipt['opaque_root_reference_changes']=copy.deepcopy(review['opaque_root_reference_changes'])
    if review.get('retargeted_bodies'):receipt['retargeted_bodies']=copy.deepcopy(review['retargeted_bodies'])
    if review.get('retargeted_values'):receipt['retargeted_values']=copy.deepcopy(review['retargeted_values'])
    return dict(data=base64.b64encode(payload).decode(),has_changes=True,review=receipt,descriptions=descriptions,source_descriptions=sources,
        requested=requested,changed_ids=sorted(changed),new_ids=sorted(new),removed_ids=sorted(removed),verification=verification,externals=externals,
        version_code=version_code,version_code_resolved=True,repository=request['repository'],platform=request['platform'],repository_version=request['repository_version'])
