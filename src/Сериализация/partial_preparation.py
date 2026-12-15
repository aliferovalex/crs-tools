"""Bind a local partial-CF overlay to coherent current repository snapshots.

The returned binding is a preparation gate, not a packet or write permission.
Reference-changing overlays use the shared verified dependency reader.
"""
from frozen_inputs import frozen_bytes
from dataclasses import dataclass,field
from contextlib import contextmanager
import base64
import copy
from pathlib import Path
import uuid

import commit_artifacts
import workspace_index
import compiled_metadata
import compiled_graph
import external_data
import external_dependencies
import cf_records
import metadata_context
import native_metadata as s
import native_configuration_reader
import native_object_reader
import native_streams
import partial_baseline
import partial_cf
import partial_compilation
import partial_form_files
import partial_resource_files
import partial_vendor_support
import bootstrap_ancestors
import common_attribute_context
import common_attribute_references
import native_collections
import repository_baseline
import repository_cache
import repository_metadata
import resource_limits as limits
import serialization_context as contexts


@dataclass
class BoundOverlay:
    review: dict
    objects: dict
    frames: dict
    before: dict
    after: dict
    changed: dict
    receipt: dict
    relations: dict=field(default_factory=dict)
    features: dict=field(default_factory=dict)


def reviewed_resources(review):
    supplied=review.get('supplied_resource_records',[])
    indexes=review.get('compiled_information_index_records',[])
    if not isinstance(supplied,list) or any(not isinstance(key,str) for key in supplied):
        raise ValueError('Invalid supplied resource record list')
    if not isinstance(indexes,list) or any(not isinstance(key,str) for key in indexes):
        raise ValueError('Invalid compiled additional index list')
    return supplied,indexes


@contextmanager
def verified_artifact(request,kind):
    """Hold the cache fence while authenticating a reviewed CF and its basis."""
    directory=Path(request['compilation_directory']).resolve()
    review,actual=commit_artifacts.read_document(directory/'review.json')
    if actual!=commit_artifacts.checksum(request['review_sha256']):
        raise ValueError('Partial compilation review changed')
    if (review.get('schema')!=1 or review.get('kind')!=kind
            or review.get('compilation_only') is not True or review.get('has_changes') is not True):
        raise ValueError('Expected a changed local partial compilation artifact')
    for name,key in [('compiled.cf','compiled_cf_sha256'),('changes.diff','diff_sha256')]:
        path=directory/name
        if path.is_symlink() or directory not in path.resolve().parents or limits.file_digest(path)!=review[key]:
            raise ValueError('Partial compilation artifact changed: '+name)
    if str(uuid.UUID(request['repository_id']))!=review['repository_id'] or request['platform']!=review['platform']:
        raise ValueError('Partial compilation belongs to another repository/platform')
    version=str(uuid.UUID(request['repository_version']))
    if str(uuid.UUID(request['repository_version_after']))!=version:
        raise ValueError('Repository changed while obtaining partial preparation sources')
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        direct=kind=='partial-compilation'
        basis,data=repository_baseline.read_with_coverage(cache.directory,keyed=('entries',) if direct else ())
        if (basis['baseline_id']!=review['baseline_id'] or basis.get('kind')!='partial'
                or basis['cf_sha256']!=review['source_cf_sha256'] or basis['cache_generation']!=review['cache_generation']):
            raise ValueError('Partial compilation baseline changed')
        source=cache.directory/'generations'/review['cache_generation']/'base.cf'
        state_path = source.parent/workspace_index.NATIVE
        reference, fingerprint = commit_artifacts.read_document(state_path)
        if fingerprint!=review['source_state_sha256']:
            raise ValueError('Partial compilation source state was modified')
        sections=('objects','entries','packed_entries') if direct else ()
        state=workspace_index.resolve_reference(state_path,reference,keyed=sections)
        if (state['repository_id'],state['platform'],state['root_id'],state['cf_sha256'])!=(review['repository_id'],review['platform'],basis['root_id'],basis['cf_sha256']):
            raise ValueError('Partial compilation source state changed')
        objects_root,rows,objects=repository_cache.inventory(request['context'])
        if objects_root!=basis['root_id']:raise ValueError('Current context belongs to another configuration root')
        yield review,basis,data,state,source,rows,objects,directory,version


def bind(request):
    with verified_artifact(request,'partial-compilation') as verified:
        review,basis,data,state,source,rows,objects,directory,version=verified
        folder=Path(basis['manifest_file']).parent
        compilation_context=review.get('compilation_context')
        import calculation_link_retention
        import external_native_donor
        import projected_index_export
        import owner_presentation_changes

        supplied_bodies=external_native_donor.reviewed_bodies(review)
        supplied_resources,compiled_records=reviewed_resources(review)
        checked_indexes={}
        regular_records=set(review['changed_records'])-set(supplied_resources)-set(compiled_records)
        submitted={};resources=bool(partial_compilation.resource_records(data,folder/'xml',regular_records))
        metadata=review.get('compiler')=='ibcmd-bootstrap-metadata'
        form=review.get('compiler')=='ibcmd-bootstrap-form'
        presentation_mode=review.get('compiler')==owner_presentation_changes.COMPILER
        arguments={}
        supplied=review.get('supplied_form_records',[])
        if not isinstance(supplied,list):raise ValueError('Invalid supplied form record list')
        ordinary_ids=review['object_ids']
        ordinary_files=submitted
        if 'submitted_files' in review:
            submitted={name:frozen_bytes(directory/'submitted',name,proof) for name,proof in review['submitted_files'].items()}
            originals=partial_compilation.unprojected_files(directory,review)
            if originals:
                import reference_name_projection

                projected=reference_name_projection.project_partial(data,data,folder/'xml',source,submitted,originals,
                                                                     review['platform'])
                if projected!={name:submitted[name] for name in originals}:
                    raise ValueError('Projected partial XML differs from its original submission')
            _,arguments,_,changed_files,_=partial_compilation.sources(
                data,folder/'xml',directory/'submitted',review['object_ids'],snapshot=review['submitted_files'],
                originals=originals,verified_targets=submitted)
            ordinary,ordinary_files=arguments,submitted
            checked_indexes=projected_index_export.workspace_routes(data,review['object_ids'],changed_files)
            if compiled_records!=sorted(checked_indexes.keys()-set(supplied_resources)):
                raise ValueError('Compiled additional index records differ from submitted whole files')
            if supplied:
                if supplied!=sorted(partial_form_files.supplied_form_records(arguments)):
                    raise ValueError('Supplied form records differ from submitted whole files')
            if supplied_resources:
                routes=calculation_link_retention.workspace_routes(data,review['object_ids'],changed_files)
                routes.update(checked_indexes)
                if supplied_resources!=sorted(routes) or not routes.keys()<=arguments.keys():
                    raise ValueError('Supplied resource records differ from submitted whole files')
            if supplied_bodies:
                body_paths=external_native_donor.workspace_bodies(data,review['object_ids'],changed_files)
                if supplied_bodies!=sorted(body_paths) or not body_paths.keys()<=arguments.keys():
                    raise ValueError('Supplied external bodies differ from submitted whole files')
                external_native_donor.verify_workspace_paths(body_paths,objects)
            if supplied or supplied_resources or compiled_records or supplied_bodies:
                ordinary,ordinary_ids,ordinary_files=partial_compilation.ordinary_cf_inputs(
                    data,folder/'xml',arguments,submitted,set(supplied)|set(supplied_resources)|set(compiled_records)|set(supplied_bodies))
            resources=resources or partial_compilation.resource_bootstrap(ordinary)
            if metadata and not partial_compilation.metadata_bootstrap(ordinary):raise ValueError('Metadata bootstrap has no submitted declaration changes')
            if form and not any(row[0]=='--form-xml' for routes in ordinary.values() for row in routes):
                raise ValueError('Form bootstrap has no submitted form changes')
        elif resources or metadata or form or supplied or supplied_resources or compiled_records or supplied_bodies:
            raise ValueError('Bootstrap or supplied streams require submitted whole files')
        ordinary_edits=review.get('inline_changes',{}).keys()-set(supplied_bodies)
        if bool(compilation_context)!=bool(ordinary_edits or resources or metadata or form):
            raise ValueError('Missing or unexpected bootstrap compilation context')
        if compilation_context:
            bodies,_,expected_context=partial_compilation.bootstrap_inputs(
                data,folder/'xml',ordinary_ids,ordinary_files,source,review['platform'])
            declarations={key:value for key,value in compilation_context.items() if key!='native_collections'}
            if expected_context!=declarations:raise ValueError('Bootstrap compilation context differs from verified declarations')
            common_attribute_context.verify_current(expected_context,objects,data['root_id'])
            bootstrap_ancestors.verify_current(expected_context,objects)
            for oid in set(compilation_context['object_ids'])|set(compilation_context.get('external_type_owners',())):
                if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Bootstrap context changed; refresh partial basis: '+oid)
        selected=set(review['object_ids']);changed={oid:set() for oid in selected}
        for name in review['changed_records']:
            entry=data['entries'].get(name)
            if entry is None or entry['owner_id'] not in selected:raise ValueError('Partial artifact changed an unselected record')
            changed[entry['owner_id']].add(name)
        if any(not names for names in changed.values()):
            # Selected no-op owners are context, not changes to send later.
            changed={oid:names for oid,names in changed.items() if names}
        if not changed:raise ValueError('Partial artifact has no changed native owners')
        fragment='fragment_records' in review
        if fragment:
            old_entries,new_entries=partial_cf.bind(source,directory/'compiled.cf',data,state,review,arguments)
        else:
            old_entries,_=cf_records.record_fingerprints(source)
            new_entries,_=cf_records.record_fingerprints(directory/'compiled.cf')
        if old_entries.keys()!=new_entries.keys():raise ValueError('Bound partial CF record inventory changed')
        actual={name for name in old_entries if old_entries[name]!=new_entries[name]}-{'versions'}
        if actual!=set(review['changed_records']):raise ValueError('Bound partial CF differs outside reviewed records')
        native_home_forms={};home_old={};home_new={}
        home_keys={key for key,route in partial_resource_files.root_resource_routes(data).items()
                   if route['codec']=='HomePageWorkArea' and key in actual}
        if home_keys:
            import partial_home_page

            home_old,home_new=partial_home_page.transition(data,data,folder/'xml',submitted,source,review['platform'])
            native_home_forms=home_old|home_new
            partial_home_page.verify_current(native_home_forms,state,rows,objects)
        for oid in changed:
            if oid not in rows or rows[oid]!=review['source_objects'][oid] or rows[oid]!=state['objects'][oid]:
                raise ValueError('Partial compilation source object version changed: '+oid)
            declared=data['objects'][oid]
            if (rows[oid]['local'],rows[oid]['class_id'],rows[oid]['parent_id'])!=(declared['local_version'],declared['class_id'],declared['parent_id']):
                raise ValueError('Current object differs from frozen partial coverage: '+oid)
        required=set(changed)
        if compilation_context:
            required.update(compilation_context['object_ids'])
            required.update(compilation_context.get('external_type_owners',()))
        for oid in changed:
            definition=data['objects'][oid]['definition']
            if definition is not None and definition['kind'].endswith('Form'):required.add(rows[oid]['parent_id'])
        snapshots=request.get('snapshots')
        if not isinstance(snapshots,dict) or not required<=snapshots.keys():raise ValueError('Missing current partial preparation snapshots')
        frames={}
        for oid in required:
            frame=contexts.read(dict(snapshot=snapshots[oid]),oid,context_objects=objects)
            compiled_metadata.validate_graph(frame,oid,objects,allow_bound_dependency=True)
            frames[oid]=frame
        before=cf_records.read_records(source,required|{name for names in changed.values() for name in names})
        bound_ids={oid for oid in changed if s.val(frames[oid].metadata[4])!=s.ZERO}
        bound_parents={s.val(frames[oid].metadata[3]) for oid in bound_ids}
        if presentation_mode:
            identity=('class_id','parent_id','original','local')
            parent_changed=any(rows[parent][key]!=state['objects'].get(parent,{}).get(key)
                               for parent in bound_parents for key in identity)
        else:
            parent_changed=any(rows[parent]!=state['objects'].get(parent) for parent in bound_parents)
        if parent_changed:
            raise ValueError('Root-owned update parent changed; refresh partial basis')
        missing_parents=bound_parents-before.keys()
        parent_bodies=cf_records.read_records(source,missing_parents) if missing_parents else {}
        target=directory/'compiled.cf'
        # A bootstrap may require additional read-only owners for graph checks.
        # The verified fragment inventory proves which records it can replace.
        after=before | cf_records.read_records(target,before.keys() & new_entries.keys())
        if supplied_bodies:
            external_native_donor.verify_collections(before,after,review['platform'],set(supplied_bodies),rows)
        if presentation_mode:
            presentations=owner_presentation_changes.workspace_plan(data,folder/'xml',changed,submitted)
            if not presentations or actual!=presentations.keys() or arguments.keys()!=presentations.keys():
                raise ValueError('Presentation compilation differs from the submitted declarations')
            for oid,edit in presentations.items():
                owner_presentation_changes.verify(before[oid],after[oid],edit)
        for key,route in checked_indexes.items():
            projected_index_export.verify_target(route,after[route['owner_id']],after[key],submitted[route['path']],label='Partial compiled')
        for key in home_keys:
            partial_home_page.verify_links(home_old,before[key])
            partial_home_page.verify_links(home_new,after[key])
        replacement=partial_vendor_support.submitted_replacement(data,directory/'submitted',review.get('submitted_files',{}))
        partial_vendor_support.verify_replacement(data,replacement,actual,after)
        if compilation_context:
            preserved={}
            for oid in sorted(bodies):
                children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
                preserved[oid]=native_collections.verify(before[oid],after[oid],oid,
                    data['objects'][oid]['definition']['kind'],review['platform'],children)
            if preserved!=compilation_context.get('native_collections',{}):
                raise ValueError('Bootstrap preserved collection proof differs from native bodies')
            external_functions=expected_context.get('external_source_functions',{})
        elif submitted:
            import bootstrap_context

            external_functions=bootstrap_context.plan_external_functions(data,folder/'xml',selected&actual,submitted,source,
                reference_owners=partial_compilation.declaration_context_owners(data,selected))
        else:
            external_functions={}
        for oid,row in external_functions.items():
            native_collections.verify_external_descriptor(oid,row,frames[oid].metadata)
            native_collections.verify_external_functions(after[oid],oid,row['members'],native_collections.external_function_signature(row))
        for oid,frame in frames.items():
            if s.inflate(frame.data)!=before[oid]:raise ValueError('Current snapshot body differs from partial source CF: '+oid)
            if oid not in changed and before[oid]!=after[oid]:raise ValueError('Partial compiler changed a binding owner')
        owners={}
        for oid in changed:
            definition=data['objects'][oid]['definition']
            if definition is None:continue
            name=definition['path']
            node=partial_baseline.metadata(folder/'xml'/name,oid,data['files'][name]['sha256'])
            owners[oid]=dict(id=oid,kind=definition['kind'],path=name,node=node)
            if s.val(frames[oid].metadata[9])!=definition['name']:
                raise ValueError('Current source metadata name differs from partial definition')
            if set(compiled_graph.features(owners[oid]))!={s.val(value) for value in frames[oid].metadata[13][1:]}:
                raise ValueError('Current source features differ from partial definition')
        assets={**native_streams.named_style_owners(data['objects'],state['root_id']),**native_streams.asset_owners(owners)}
        root_routes=partial_resource_files.opaque_root_routes(data)
        help_routes={key:route for key,route in partial_resource_files.opaque_help_routes(data,changed).items() if key in actual}
        form_routes={key:route for key,route in partial_form_files.opaque_routes(data,changed).items()
                     if key in actual}
        if help_routes:
            import opaque_help

            opaque_help.verify_current_ancestors(data,help_routes,rows,state,objects)
            opaque_help.source_owners(data,review['platform'],source,help_routes)
        if form_routes:
            import native_owner_paths

            native_owner_paths.verify_current_ancestors(data,form_routes,rows,state,objects,label='Form module')
            partial_form_files.verify_opaque_paths(data,source,review['platform'],form_routes)
        sources=[];graph_changes=set();feature_updates={};inline_edits={};root_links={};opaque_form_graph={}
        for oid,names in changed.items():
            frame=frames[oid];definition=data['objects'][oid]['definition']
            owner_assets=assets
            if definition is not None and oid in names:
                name=definition['path']
                if name in submitted:
                    node=partial_baseline.metadata_xml(submitted[name],oid)
                    edits=partial_compilation.inline_changes(owners[oid]['node'],node)
                    if any(edits.values()):
                        inline_edits[oid]=edits;feature_updates[oid]=compiled_graph.features(dict(id=oid,node=node));graph_changes.add(oid)
            left=s.Parser(before[oid].decode('utf-8-sig')).documents();right=s.Parser(after[oid].decode('utf-8-sig')).documents()
            common=oid
            opaque_root=definition is None and oid==state['root_id']
            if definition is None and not opaque_root:
                if oid in names or before[oid]!=after[oid]:
                    raise ValueError('Resource preparation must preserve the native owner body')
                for key in names:
                    routed=arguments.get(key,())
                    route=form_routes.get(key)
                    if route:
                        allowed={(partial_form_files.OPAQUE_MODULE_OPTION,route['module']),
                                 (partial_form_files.OPAQUE_LAYOUT_OPTION,route['path'])}
                        if route['owner_id']!=oid or not routed or any(row[:2] not in allowed for row in routed):
                            raise ValueError('Invalid resource route for opaque form: '+key)
                        if partial_form_files.verify_opaque_edit(data,folder/'xml',{path:raw for _,path,raw in routed},
                                route,before[key],after[key]):
                            graph_changes.add(oid);opaque_form_graph[oid]=route
                        continue
                    route=help_routes.get(key)
                    if (route is None or route['owner_id']!=oid or not routed
                            or any(option!=partial_compilation.opaque_resource_option(help_routes,key,path)
                                   for option,path,_ in routed)):
                        raise ValueError('Invalid Help route for opaque metadata owner: '+key)
                    opaque_help.verify_owner(route,before[oid])
                kind=route['kind']
                owner_assets={**assets,oid:dict(kind=kind,object_id=oid)}
            else:
                kind=definition['kind'] if definition is not None else 'Configuration'
            if oid in bound_ids:
                compiled_metadata.verify_update_owner(frame,oid,objects,state['root_id'],review['platform'],
                    lambda parent: before.get(parent,parent_bodies.get(parent)))
                classes={cls for _,cls in metadata_context.children(frame.metadata)}
                if (native_object_reader.stored_collections(left,kind,classes)
                        !=native_object_reader.stored_collections(right,kind,classes)):
                    raise ValueError('Changing stored children of metadata with a bound repository owner is unsupported')
            if kind=='Configuration':
                groups=native_configuration_reader.contained_objects(left,oid,review['platform'])
                common=groups[native_configuration_reader.ROOT_FEATURE_CLASS]
            if opaque_root:
                if (s.val(frame.metadata[2])!=native_configuration_reader.ROOT_CLASS
                        or oid in names or before[oid]!=after[oid]
                        or common not in native_streams.identities(frame.metadata)):
                    raise ValueError('Partial resource requires the unchanged native configuration root')
                for key in names:
                    routed=arguments.get(key,())
                    if (not routed or key.partition('.')[0] not in (oid,common)
                            or any(option!=partial_compilation.opaque_resource_option(root_routes,key,path)
                                   for option,path,_ in routed)):
                        raise ValueError('Invalid resource route for opaque configuration root: '+key)
                owner=dict(kind=kind,object_id=oid)
                owner_assets={**assets,oid:owner,common:owner}
            expected_name=definition['name'] if definition is not None else s.val(frame.metadata[9])
            for tree in (left,right):compiled_graph.common_identity(tree,common,expected_name)
            if not presentation_mode and compiled_metadata.guid_counts(left)!=compiled_metadata.guid_counts(right):
                graph_changes.add(oid)
            if kind=='CommonAttribute':
                import common_form_attributes
                graph_changes.update(common_form_attributes.changed_rules(before,after,{oid}))
                previous_roles=common_attribute_references.roles(left)
                confirmed=s.metadata_relations(frame.metadata[14])
                if (previous_roles!=common_attribute_references.roles(right)
                        or any(key!=oid and confirmed.get(key)!=flag for key,flag in previous_roles.items())):
                    graph_changes.add(oid)
            streams=names-{oid}
            if streams:
                payloads=external_data.extract_many(s.decode_storage(snapshots[oid]),{oid},partial_externals=True)[oid]
                saved={row['name']:s.inflate(base64.b64decode(row['data'],validate=True)) for row in payloads['externals'] if row['name'] in streams}
                if not streams<=saved.keys():raise ValueError('Changed partial streams need explicit current snapshot payloads')
                roles=native_streams.roles(kind,oid,streams,owner_assets)
                for name in streams:
                    if saved[name]!=before[name]:raise ValueError('Current snapshot stream differs from partial source CF: '+name)
                    if name in form_routes:continue
                    role=roles[name]
                    if role in native_streams.STRUCTURED_ROLES:
                        old=external_dependencies.stream_references(kind,oid,before[oid],{name:before[name]},owner_assets)
                        new=external_dependencies.stream_references(kind,oid,after[oid],{name:after[name]},owner_assets)
                        if opaque_root:root_links[name]=(old,new)
                        elif old!=new or (role=='managed-form' and any(
                                option=='--form-xml' for option,_,_ in arguments.get(name,()))):
                            graph_changes.add(oid)
                    elif role=='module':
                        import module_commit
                        if module_commit.module_companions(before[name])!=module_commit.module_companions(after[name]):
                            raise ValueError('Partial module changed non-text companions')
                    elif name not in replacement and native_streams.bootstrap_route(owner_assets,name) is None:
                        raise ValueError('Unsupported partial binding stream role: '+role)
            sources.append(dict(id=oid,local=rows[oid]['local'],original=rows[oid]['original'],
                snapshot_sha256=repository_cache.digest(s.decode_storage(snapshots[oid])),
                body_sha256=repository_cache.digest(before[oid]),target_body_sha256=repository_cache.digest(after[oid]),changed_records=sorted(names)))
        if inline_edits!=review.get('inline_changes',{}):raise ValueError('Partial inline change review differs from whole declarations')
        relations={};dependency_ids=set()
        if graph_changes:
            import partial_dependencies
            source_inventory=data['entries'] if fragment else old_entries
            with cf_records.open_cf_records(source,expected_names=source_inventory,file_backed=True) as source_record, \
                    cf_records.open_cf_records(target,expected_names=new_entries) as target_record:
                source_cache=before|parent_bodies;target_cache=dict(after)

                def selected_records(read, cache, names):
                    for name in sorted(set(names)-cache.keys()):
                        cache[name]=read(name)[1]
                    return {name:cache[name] for name in names}

                def effective_record(key):
                    return target_record(key) if key in new_entries else source_record(key)

                relations,dependency_ids=partial_dependencies.reconcile(request,review,data,state,objects,rows,frames,
                    {oid:changed[oid] for oid in graph_changes},source,folder,feature_updates=feature_updates,
                    read_source=lambda names:selected_records(source_record,source_cache,names),
                    read_target=lambda names:selected_records(effective_record,target_cache,names),
                    iter_source_bodies=lambda ids:((oid,source_record(oid)[1]) for oid in ids),opaque_forms=opaque_form_graph,
                    native_home_forms=native_home_forms)
            dependency_ids=set(dependency_ids)
        if any(old!=new for old,new in root_links.values()):
            import partial_dependencies
            root=state['root_id']
            relation,dependencies=partial_dependencies.reconcile_opaque_resource_links(data,state,objects,rows,root,
                before[root],root_links,source,folder/'xml',native_home_forms=native_home_forms)
            if s.metadata_relations(relation)!=s.metadata_relations(frames[root].metadata[14]):relations[root]=relation
            dependency_ids.update(dependencies)
        if repository_cache.cf_digest(source)!=basis['cf_sha256'] or limits.file_digest(target)!=review['compiled_cf_sha256']:
            raise ValueError('Partial CF changed during source binding')
        if limits.file_digest(directory/'review.json')!=request['review_sha256'] or limits.file_digest(directory/'changes.diff')!=review['diff_sha256']:
            raise ValueError('Partial artifacts changed during source binding')
        receipt=dict(schema=1,kind='partial-source-binding',repository_id=review['repository_id'],platform=review['platform'],
            repository_version=version,baseline_id=basis['baseline_id'],compilation_sha256=request['review_sha256'],
            source_cf_sha256=basis['cf_sha256'],compiled_cf_sha256=review['compiled_cf_sha256'],
            context_sha256=repository_cache.digest(metadata_context.context_bytes(request['context'])),sources=sources,
            source_verified=True,reference_graph_unchanged=not (graph_changes or relations),reference_graph_verified=True,
            dependency_ids=sorted(dependency_ids-set(changed)),
            captured=False,committed=False,packet_ready=False)
        if inline_edits:receipt['inline_changes']=inline_edits
        if compilation_context:receipt['compilation_context']=compilation_context
        if supplied:receipt['supplied_form_records']=supplied
        if supplied_resources:receipt['supplied_resource_records']=supplied_resources
        external_native_donor.copy_body_report(review,receipt)
        if compiled_records:receipt['compiled_information_index_records']=compiled_records
        return BoundOverlay(review,objects,frames,before,after,changed,receipt,relations,feature_updates)


def validate(request):return bind(request).receipt


def prepare(request):
    """Build one local CRS packet from a verified identity-preserving overlay.

    This internal entry neither promotes the baseline nor authorizes transport.
    Unknown unchanged streams remain version references, not empty payloads.
    """
    import configuration_commit
    import native_content
    import packet_builder as packets
    import platform_profiles
    if not platform_profiles.legacy(request['platform']):raise ValueError('Partial preparation requires legacy profile')
    review=commit_artifacts.load(Path(request['compilation_directory'])/'review.json')
    if review.get('kind')=='partial-structure-compilation':
        import partial_structure_preparation
        return partial_structure_preparation.prepare(request)
    bound=bind(request)
    repository=request['repository']
    if not isinstance(repository,str) or not repository:raise ValueError('Missing repository identity')
    changed={};source_descriptions=[];externals=[];verification=[];version_code='';version_resolved=False
    kept=dict(bound.objects)
    for oid,names in sorted(bound.changed.items()):
        frame=bound.frames[oid];body=bound.after[oid];streams=names-{oid}
        if s.val(frame.metadata[2])==native_configuration_reader.ROOT_CLASS:
            version_code=native_configuration_reader.configuration_version(s.Parser(body.decode('utf-8-sig')).documents(),oid,request['platform'])
            version_resolved=True
        entry=native_content.compiled_stream_updates(copy.deepcopy(frame.docs),frame.saved,body,oid,
                                                     {name:bound.after[name] for name in streams},platform=request['platform'])
        if oid in bound.relations:entry.docs[0][14]=copy.deepcopy(bound.relations[oid])
        if oid in bound.features:entry.docs[0][13]=[s.atom(len(bound.features[oid]))]+[s.atom(value) for value in bound.features[oid]]
        original=packets.descriptor_version(frame.metadata,7)
        source=packets.description(frame.metadata,original,packets.descriptor_version(frame.metadata,8))
        source.update(version=int(s.val(frame.metadata[5])),own_version=int(s.val(frame.metadata[6])),deleted=False)
        source_descriptions.append(source)
        local=packets.content_version(body)
        packets.commit_metadata(entry.docs[0],original,local)
        changed[oid]=entry;kept[oid]=entry.docs
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
        verification.append(entry.verification())
        if oid in bound.relations:verification[-1]['relations']=s.metadata_relations(entry.docs[0][14])
        if oid in bound.features:verification[-1]['features']=list(bound.features[oid])
        if s.val(frame.metadata[4])!=s.ZERO:
            verification[-1].update(parent_id=s.val(frame.metadata[3]),owner_id=s.val(frame.metadata[4]))
    descriptions,requested=packets.project_request(kept,changed)
    directory=Path(request['compilation_directory'])
    for name,expected in [('review.json',request['review_sha256']),('compiled.cf',bound.review['compiled_cf_sha256']),('changes.diff',bound.review['diff_sha256'])]:
        if limits.file_digest(directory/name)!=expected:raise ValueError('Partial artifacts changed during packet assembly')
    records=(entry.packet_record() for entry in changed.values())
    fields,payload=packets.preparation_payload(configuration_commit.final_graph(bound.objects,kept,list(changed),set()),
                                                records,request.get('packet_output'))
    fields.update(repository_metadata.source_revision_fields(bound.frames[oid].metadata for oid in changed))
    receipt=dict(bound.receipt,kind='partial-preparation',has_changes=True,packet_ready=True,packet_sha256=packets.payload_digest(payload),
                 diff_file=str((directory/'changes.diff').resolve()),diff_sha256=bound.review['diff_sha256'])
    return dict(**fields,has_changes=True,review=receipt,descriptions=descriptions,
                requested=requested,source_descriptions=source_descriptions,changed_ids=list(changed),new_ids=[],removed_ids=[],externals=externals,verification=verification,
                version_code=version_code,version_code_resolved=version_resolved,repository=repository,platform=request['platform'],
                repository_version=request['repository_version'])
