"""Bind a local partial-CF overlay to coherent current repository snapshots.

The returned binding is a preparation gate, not a packet or write permission.
Reference-changing overlays use the shared verified dependency reader.
"""
from dataclasses import dataclass,field
from contextlib import contextmanager
import base64
import copy
from pathlib import Path
import uuid

import commit_artifacts
import compiled_metadata
import compiled_graph
import external_data
import external_dependencies
import ibcmd_backend
import metadata_context
import native_metadata as s
import native_configuration_reader
import native_object_reader
import native_streams
import partial_baseline
import partial_compilation
import partial_resource_files
import partial_vendor_support
import bootstrap_context
import common_attribute_context
import common_attribute_references
import native_collections
import repository_baseline
import repository_cache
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


@contextmanager
def verified_artifact(request,kind):
    """Hold the cache fence while authenticating a reviewed CF and its basis."""
    directory=Path(request['compilation_directory']).resolve()
    raw=commit_artifacts.read_raw(directory/'review.json')
    if repository_cache.digest(raw)!=commit_artifacts.checksum(request['review_sha256']):
        raise ValueError('Partial compilation review changed')
    review=commit_artifacts.decode(raw)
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
        basis=repository_baseline.read(cache.directory)
        if (basis['baseline_id']!=review['baseline_id'] or basis.get('kind')!='partial'
                or basis['cf_sha256']!=review['source_cf_sha256'] or basis['cache_generation']!=review['cache_generation']):
            raise ValueError('Partial compilation baseline changed')
        folder=Path(basis['manifest_file']).parent
        data=partial_baseline.verify(folder,basis)
        source=cache.directory/'generations'/review['cache_generation']/'base.cf'
        if limits.file_digest(source.parent/'repository-state.json')!=review['source_state_sha256']:
            raise ValueError('Partial compilation source state was modified')
        state=commit_artifacts.load(source.parent/'repository-state.json')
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
        submitted={};resources=bool(partial_compilation.resource_records(data,folder/'xml',review['changed_records']))
        metadata=review.get('compiler')=='ibcmd-bootstrap-metadata'
        form=review.get('compiler')=='ibcmd-bootstrap-form'
        arguments={}
        if 'submitted_files' in review:
            submitted={name:partial_compilation.frozen_file(directory/'submitted',name,proof).read_bytes() for name,proof in review['submitted_files'].items()}
            _,arguments,_,_=partial_compilation.sources(data,folder/'xml',directory/'submitted',review['object_ids'],snapshot=review['submitted_files'])
            resources=resources or partial_compilation.resource_bootstrap(arguments)
            if metadata and not partial_compilation.metadata_bootstrap(arguments):raise ValueError('Metadata bootstrap has no submitted declaration changes')
            if form and not any(row[0]=='--form-xml' for routes in arguments.values() for row in routes):
                raise ValueError('Form bootstrap has no submitted form changes')
        elif resources or metadata or form:raise ValueError('Bootstrap requires submitted whole files')
        if bool(compilation_context)!=bool(review.get('inline_changes') or resources or metadata or form):
            raise ValueError('Missing or unexpected bootstrap compilation context')
        if compilation_context:
            bodies=partial_compilation.bootstrap_bodies(data,folder/'xml',review['object_ids'],submitted)
            _,expected_context=bootstrap_context.build_for_cf(data,folder/'xml',bodies,submitted,source,review['platform'],
                owners=review['object_ids'],preserve_children=bodies)
            declarations={key:value for key,value in compilation_context.items() if key!='native_collections'}
            if expected_context!=declarations:raise ValueError('Bootstrap compilation context differs from verified declarations')
            common_attribute_context.verify_current(expected_context,objects,data['root_id'])
            for oid in compilation_context['object_ids']:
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
        old_entries,_=ibcmd_backend.record_fingerprints(source)
        new_entries,_=ibcmd_backend.record_fingerprints(directory/'compiled.cf')
        if old_entries.keys()!=new_entries.keys():raise ValueError('Bound partial CF record inventory changed')
        actual={name for name in old_entries if old_entries[name]!=new_entries[name]}-{'versions'}
        if actual!=set(review['changed_records']):raise ValueError('Bound partial CF differs outside reviewed records')
        for oid in changed:
            if oid not in rows or rows[oid]!=review['source_objects'][oid] or rows[oid]!=state['objects'][oid]:
                raise ValueError('Partial compilation source object version changed: '+oid)
            declared=data['objects'][oid]
            if (rows[oid]['local'],rows[oid]['class_id'],rows[oid]['parent_id'])!=(declared['local_version'],declared['class_id'],declared['parent_id']):
                raise ValueError('Current object differs from frozen partial coverage: '+oid)
        required=set(changed)
        if compilation_context:required.update(compilation_context['object_ids'])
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
        before=ibcmd_backend.read_records(source,required|{name for names in changed.values() for name in names})
        bound_ids={oid for oid in changed if s.val(frames[oid].metadata[4])!=s.ZERO}
        bound_parents={s.val(frames[oid].metadata[3]) for oid in bound_ids}
        if any(rows[parent]!=state['objects'].get(parent) for parent in bound_parents):
            raise ValueError('Root-owned update parent changed; refresh partial basis')
        missing_parents=bound_parents-before.keys()
        parent_bodies=ibcmd_backend.read_records(source,missing_parents) if missing_parents else {}
        target=directory/'compiled.cf'
        after=ibcmd_backend.read_records(target,set(before))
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
        sources=[];graph_changes=set();feature_updates={};inline_edits={};root_links={}
        for oid,names in changed.items():
            frame=frames[oid];definition=data['objects'][oid]['definition']
            owner_assets=assets
            if definition is not None and oid in names:
                name=definition['path']
                proof=review.get('submitted_files',{}).get(name)
                if proof is not None:
                    node=partial_baseline.metadata(partial_compilation.frozen_file(directory/'submitted',name,proof),oid,proof['sha256'])
                    edits=partial_compilation.inline_changes(owners[oid]['node'],node)
                    if any(edits.values()):
                        inline_edits[oid]=edits;feature_updates[oid]=compiled_graph.features(dict(id=oid,node=node));graph_changes.add(oid)
            left=s.Parser(before[oid].decode('utf-8-sig')).documents();right=s.Parser(after[oid].decode('utf-8-sig')).documents()
            common=oid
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
            if definition is None:
                if (oid!=state['root_id'] or s.val(frame.metadata[2])!=native_configuration_reader.ROOT_CLASS
                        or oid in names or before[oid]!=after[oid]
                        or common not in native_streams.identities(frame.metadata)):
                    raise ValueError('Partial resource requires the unchanged native configuration root')
                for key in names:
                    routed=arguments.get(key,())
                    if (not routed or key.partition('.')[0] not in (oid,common)
                            or any(option!=partial_compilation.opaque_root_option(root_routes,key,path)
                                   for option,path,_ in routed)):
                        raise ValueError('Invalid resource route for opaque configuration root: '+key)
                owner=dict(kind=kind,object_id=oid)
                owner_assets={**assets,oid:owner,common:owner}
            expected_name=definition['name'] if definition is not None else s.val(frame.metadata[9])
            for tree in (left,right):compiled_graph.common_identity(tree,common,expected_name)
            if compiled_metadata.guid_counts(left)!=compiled_metadata.guid_counts(right):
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
                    role=roles[name]
                    if role in native_streams.STRUCTURED_ROLES:
                        old=external_dependencies.stream_references(kind,oid,before[oid],{name:before[name]},owner_assets)
                        new=external_dependencies.stream_references(kind,oid,after[oid],{name:after[name]},owner_assets)
                        if definition is None:root_links[name]=(old,new)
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
            with ibcmd_backend.open_cf_records(source,expected_names=old_entries) as source_record, \
                    ibcmd_backend.open_cf_records(target,expected_names=new_entries) as target_record:
                source_cache=before|parent_bodies;target_cache=dict(after)

                def selected_records(read, cache, names):
                    for name in sorted(set(names)-cache.keys()):
                        cache[name]=read(name)[1]
                    return {name:cache[name] for name in names}

                relations,dependency_ids=partial_dependencies.reconcile(request,review,data,state,objects,rows,frames,
                    {oid:changed[oid] for oid in graph_changes},source,folder,feature_updates=feature_updates,
                    read_source=lambda names:selected_records(source_record,source_cache,names),
                    read_target=lambda names:selected_records(target_record,target_cache,names))
            dependency_ids=set(dependency_ids)
        if any(old!=new for old,new in root_links.values()):
            import partial_dependencies
            root=state['root_id']
            relation,dependencies=partial_dependencies.reconcile_opaque_root_links(data,state,objects,rows,root,
                before[root],root_links,source,folder/'xml')
            if s.metadata_relations(relation)!=s.metadata_relations(frames[root].metadata[14]):relations[root]=relation
            dependency_ids.update(dependencies)
        if limits.file_digest(source)!=basis['cf_sha256'] or limits.file_digest(target)!=review['compiled_cf_sha256']:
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
    changed={};descriptions=[];source_descriptions=[];externals=[];verification=[];version_code='';version_resolved=False
    kept=dict(bound.objects)
    for oid,names in sorted(bound.changed.items()):
        frame=bound.frames[oid];body=bound.after[oid];streams=names-{oid}
        if s.val(frame.metadata[2])==native_configuration_reader.ROOT_CLASS:
            version_code=native_configuration_reader.configuration_version(s.Parser(body.decode('utf-8-sig')).documents(),oid,request['platform'])
            version_resolved=True
        entry=native_content.compiled_stream_updates(copy.deepcopy(frame.docs),frame.saved,body,oid,
                                                     {name:bound.after[name] for name in streams})
        if oid in bound.relations:entry.docs[0][14]=copy.deepcopy(bound.relations[oid])
        if oid in bound.features:entry.docs[0][13]=[s.atom(len(bound.features[oid]))]+[s.atom(value) for value in bound.features[oid]]
        original=uuid.UUID(s.val(frame.metadata[7])).bytes_le+bytes(4)
        source=packets.description(frame.metadata,original,uuid.UUID(s.val(frame.metadata[8])).bytes_le+bytes(4))
        source.update(version=int(s.val(frame.metadata[5])),own_version=int(s.val(frame.metadata[6])),deleted=False)
        source_descriptions.append(source)
        local=packets.content_version(body)
        packets.commit_metadata(entry.docs[0],original,local)
        changed[oid]=entry;kept[oid]=entry.docs
        descriptions.append(packets.description(entry.docs[0],original,local))
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
        verification.append(dict(id=oid,body_sha256=repository_cache.digest(body),
            streams=native_content.stream_proof(entry.externals,bound.after)))
        if oid in bound.relations:verification[-1]['relations']=s.metadata_relations(entry.docs[0][14])
        if oid in bound.features:verification[-1]['features']=list(bound.features[oid])
        if s.val(frame.metadata[4])!=s.ZERO:
            verification[-1].update(parent_id=s.val(frame.metadata[3]),owner_id=s.val(frame.metadata[4]))
    requested=[];changed_descriptions={row['id']:row for row in descriptions}
    for oid,docs in kept.items():
        if oid in changed_descriptions:requested.append(changed_descriptions[oid]);continue
        header,original,local=packets.retained_header(docs[0])
        kept[oid]=[header,*docs[1:]]
        requested.append(packets.description(header,original,local))
    payload=packets.assemble(configuration_commit.final_graph(bound.objects,kept,list(changed),set()),[
        packets.ObjectRecord(oid,s.text_bytes(entry.docs),s.compress(entry.body),entry.streams) for oid,entry in changed.items()])
    if len(payload)>limits.get('packet_bytes'):raise ValueError('Partial packet exceeds packet_bytes')
    directory=Path(request['compilation_directory'])
    for name,expected in [('review.json',request['review_sha256']),('compiled.cf',bound.review['compiled_cf_sha256']),('changes.diff',bound.review['diff_sha256'])]:
        if limits.file_digest(directory/name)!=expected:raise ValueError('Partial artifacts changed during packet assembly')
    receipt=dict(bound.receipt,kind='partial-preparation',has_changes=True,packet_ready=True,packet_sha256=repository_cache.digest(payload),
                 diff_file=str((directory/'changes.diff').resolve()),diff_sha256=bound.review['diff_sha256'])
    return dict(data=base64.b64encode(payload).decode(),has_changes=True,review=receipt,descriptions=descriptions,
                requested=requested,source_descriptions=source_descriptions,changed_ids=list(changed),new_ids=[],removed_ids=[],externals=externals,verification=verification,
                version_code=version_code,version_code_resolved=version_resolved,repository=repository,platform=request['platform'],
                repository_version=request['repository_version'])
