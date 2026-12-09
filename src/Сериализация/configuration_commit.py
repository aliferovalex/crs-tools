"""Compile complete export changes through ibcmd-rs, then build one CRS packet."""
import base64,copy,uuid
from collections import ChainMap,defaultdict
from pathlib import Path
import metadata_context
import native_metadata as s
import packet_builder as packets
import serialization_context as contexts
import configuration_export as export
import compiled_metadata
import compiled_creation
import metadata_targets
import platform_profiles
import compiled_graph
import repository_metadata


def prepare(request, *, objects=None, inputs=None):
    if objects is None:objects=metadata_context.context_objects(request['context'])
    if inputs is None:inputs=export.complete_inputs(request)
    (_,_,baseline,_),(_,files,target,_)=inputs
    plan=export.plan(request,objects=objects,inputs=inputs)
    files,target=export.without_obsolete_files(files,target,plan.get('obsolete_resource_files',{}))
    new_ids = set(plan['new_ids'])
    removals_by_parent = defaultdict(dict)
    for oid in plan['removed_ids']:
        parent = s.val(objects[oid][0][3])
        removals_by_parent[parent][oid] = baseline[oid]
    additions_by_parent = defaultdict(dict)
    for oid in plan['new_ids']:
        record = target[oid]
        additions_by_parent[record['parent_id']][oid] = record

    changes=[]
    for operation in plan['operations']:
        if operation['operation']=='Удаление':continue
        kind=operation['kind'];oid=operation['object_id']
        record=target[oid]
        text=export.object_xml(record)
        row=dict(object_id=oid,kind=kind,object_xml=text)
        row['_new']=oid in new_ids
        row['_record']=record
        row['_position']=operation.get('position')
        row['_removed_children']=removals_by_parent.get(oid,{})
        row['_new_children']=additions_by_parent.get(oid,{})
        if kind.endswith('Form'):
            row['form_xml']=export.form_xml(record,files)
        changes.append(row)
    # Compilation can rebuild a dependent record whose XML did not change.
    # Its source version must already be available before observing the CF delta.
    plan['snapshot_ids']=list(objects) if changes else list(plan['removed_ids'])
    # Reference/type checks and owner bindings use authoritative version storage.
    plan['needs_storage']=bool(changes)
    return plan,changes


def final_graph(objects,kept,changed,removed,new_ids=(),*,requested_only=()):
    a=s.atom;order=list(kept);graph=[[a(0)] for _ in range(15)]
    graph[0]=[a(len(order))];graph[3]=[a(len(order))];graph[4]=[a(len(objects)+len(new_ids))]
    for oid in order:
        graph[0].extend([a(oid),packets.descriptor(kept[oid][0])]);graph[3].extend([a(oid),kept[oid][0][3]])
    for oid in objects:graph[4].extend([a(oid),a(int(oid not in removed))])
    for oid in new_ids:graph[4].extend([a(oid),a(1)])
    graph[1]=[a(len(changed))];graph[2]=[a(len(changed))]
    for index in (5,7,8,9):graph[index]=[a(len(changed))]
    for oid in changed:
        rows=packets.graph_record_rows(oid,kept[oid][0])
        graph[1].append([a(oid),*copy.deepcopy(rows[1])])
        graph[2].append([a(oid),*rows[2]])
        graph[5].extend([a(oid),rows[5]])
        graph[7].extend([a(oid),rows[7]])
        for index in (8,9):graph[index].extend([a(oid),a(1)])
    for index in (8,9):
        graph[index][0]=a(len(changed)+len(requested_only))
        for oid in requested_only:
            graph[index].extend([a(oid),a(1)])
    if new_ids:
        graph[6]=[a(len(changed))]
        for oid in changed:
            descendants=[]
            seen=set()
            def collect(key):
                if key in seen:raise ValueError('Cyclic final creation tree')
                seen.add(key)
                descendants.append(key)
                for child,_ in metadata_context.children(kept[key][0]):collect(child)
            collect(oid);row=[a(len(descendants))]
            for key in descendants:row.extend([a(key),packets.descriptor(kept[key][0])])
            graph[6].extend([a(oid),row])
    graph[10]=a(int(bool(removed)));graph[12]=a(0);graph[14]=[a(1),[a(0)]]
    if removed:graph[11]=[a(len(objects))]+[s.graph_relations(oid,d[0][14]) for oid,d in objects.items()]
    return graph

def serialize(request, *, cache_source=None):
    from ibcmd_backend import Compiler
    # There is deliberately no fallback XML writer.
    with Compiler(request) as compiler:
        return compile_configuration(request,compiler,cache_source=cache_source)


def appearance_graph_changes(source,target,files,objects,before,after,removed,added):
    styles={oid for oid in removed if source[oid]['kind']=='StyleItem'}
    if not styles or not any(target[oid]['kind']=='StyleItem' for oid in added):return {}
    import object_resources
    import partial_resource_files

    consumers={oid:row for oid,row in target.items() if oid in objects and row['kind'] in ('CommonTemplate','Template')
               and styles & s.metadata_relations(objects[oid][0][14]).keys()}
    routes=object_resources.routes(consumers,codecs={'Template'})
    owners={key:row['owner_id'] for key,row in routes.items()}
    return partial_resource_files.unchanged_appearance_retargets(source,target,files,owners,before,after,styles,added)


def compile_configuration(request,compiler,*,cache_source=None):
    if not platform_profiles.legacy(request['platform']):raise ValueError('Complete configuration commit requires legacy profile')
    request=dict(request)
    request.pop('_version_index',None)
    request.pop('_storage_file_reader',None)
    request.pop('_cache_source',None)
    if cache_source is not None:
        if {'cached_version_source','storage','storage_file','snapshots','originals'} & request.keys():
            raise ValueError('Direct cache source cannot be combined with snapshots or version storage')
        request.update(cached_version_source=True,_cache_source=cache_source)
    objects=metadata_context.context_objects(request['context']);changed={};externals=[]
    inputs=export.complete_inputs(request)
    request['_xml_inputs']=inputs
    (_,_,source_inventory,_),(_,target_files,inventory,_)=inputs
    plan,changes=prepare(request,objects=objects,inputs=inputs)
    target_files,inventory=export.without_obsolete_files(target_files,inventory,plan.get('obsolete_resource_files',{}))
    if not changes:raise ValueError('Export has no changes to commit')
    if plan['target_fingerprint']!=request['target_fingerprint'] or plan['baseline_fingerprint']!=request['baseline_fingerprint']:
        raise ValueError('Export directories changed after planning')
    removed = set(plan['removed_ids'])
    root_id=next(oid for oid,docs in objects.items() if s.val(docs[0][3])==s.ZERO)
    source_descriptors={}
    if cache_source is None:
        if 'cached_version_source' in request:
            contexts.bind_cached_version(request, objects)
        else:
            for oid in plan['snapshot_ids']:
                frame=contexts.complete_frame(request, oid, objects)
                contexts.complete_original(request, oid, frame.metadata)
                source_descriptors[oid]=s.val(frame.saved[0][15])
    records={row['object_id']:row['_record'] for row in changes if not row['_new']}
    projected,renamed_ids=compiled_metadata.project_renames(objects,records,source_descriptors)
    compiler.prepare(request,plan,changes,objects)
    if effective:=compiler.projected_reference_files:
        from partial_baseline import metadata_xml

        target_files=ChainMap(effective,target_files)
        inventory={oid:dict(record,node=metadata_xml(effective[record['path']],oid),_xml_files=target_files)
                   if record['path'] in effective else record for oid,record in inventory.items()}
        for change in changes:
            record=inventory[change['object_id']]
            if record['path'] in effective:
                change['_record']=record
                change['object_xml']=export.object_xml(record)
            if change['kind'].endswith('Form'):
                change['form_xml']=export.form_xml(record,target_files)
    graph_only=appearance_graph_changes(source_inventory,inventory,target_files,objects,compiler.before,compiler.after,
                                        removed,plan['new_ids'])
    graph_only={oid:links for oid,links in graph_only.items() if oid not in compiler.delta.objects}
    compiler.object_ids.update(graph_only)
    native_or_renamed=compiler.delta.objects.keys()|renamed_ids|graph_only.keys()
    changes[:]=[row for row in changes if row['_new'] or row['object_id'] in native_or_renamed
                or row['_position'] is not None and row['_position']!=int(s.val(objects[row['object_id']][0][10]))]
    import native_references
    position_changes={op['object_id'] for op in plan['operations'] if op.get('position_changed')}
    position_only=position_changes-native_or_renamed
    order_changes=set(plan.get('collection_position_ids',()))
    request=dict(request,_compiled_types=compiled_graph.TypeIndex(inventory,compiler.after,request['platform']),
                 _source_types=compiled_graph.TypeIndex(source_inventory,compiler.before,request['platform']),
                 _position_changes=order_changes)
    planned={row['object_id'] for row in changes}
    positions=export.positions(inventory)
    for oid in sorted((compiler.delta.objects.keys()|graph_only.keys())-removed-planned):
        record=inventory[oid];kind=export.runtime_kind(record,inventory)
        position=None if s.val(objects[oid][0][4])==root_id else positions.get(oid)
        row=dict(object_id=oid,kind=kind,object_xml=export.object_xml(record),
                 _new=False,_record=record,_position=position,_removed_children={},_new_children={})
        if kind.endswith('Form'):row['form_xml']=export.form_xml(record,target_files)
        changes.append(row)
        plan['operations'].append(dict(operation='Изменение',object_id=oid,kind=kind,xml_path=str(Path(request['directory'])/record['path']),changed_files=[],implicit=True))
    if not changes:raise ValueError('Compiled configuration has no native or position changes')
    for row in changes:
        if row['_new']:continue
        oid=row['object_id']
        if oid in position_only:row['_position_only']=True
        else:compiled_metadata.validate_xml(row)
    import common_form_attributes
    attributes={row['object_id'] for row in changes if not row['_new'] and row['kind']=='CommonAttribute'}
    availability=common_form_attributes.changed_rules(compiler.before,compiler.after,attributes)
    checked_forms={row['object_id'] for row in changes if not row.get('_position_only') and row['kind'].endswith('Form')}
    watchers=common_form_attributes.retained_watchers(objects,availability,removed|checked_forms)
    common_form_attributes.verify_retained(request['_compiled_types'],compiler.after,watchers)
    reader=native_references.Catalog(request,metadata_targets.final(objects,inventory,allow_rename=True),source_objects=objects)
    request=dict(request,_native_references=reader,_repository_root=root_id)
    compiled={}
    if plan['new_ids']:
        root_saved=contexts.complete_frame(request, root_id, objects).saved
        known=set(objects)
        for oid,docs in objects.items():
            known.update(s.val(v) for v in docs[0][13][1:])
            known.update(compiled_metadata.guid_counts(s.Parser(compiler.before[oid].decode('utf-8-sig')).documents()))
        creation_objects=dict(projected)
        for row in sorted(changes,key=lambda item:item['_record']['path'].count('/')):
            if not row['_new']:continue
            oid=row['object_id'];entry=compiled_creation.allocate(request,row,creation_objects,compiler.after,root_saved,inventory)
            creation_objects[oid]=entry.docs
            identity=next(v for v in reader.targets.targets if v.object_id==oid)
            generated=list(compiled_graph.generated(row['_record']))
            declared=[oid]+list(native_references.feature_ids(entry.docs[0]))+generated
            identifiers=set(declared)
            if len(identifiers)!=len(declared):raise ValueError('Created object/type/feature UUIDs are not disjoint')
            if identifiers&known:raise ValueError('Created object/type/feature UUID collides with an existing identity')
            known.update(identifiers);compiled[oid]=entry;reader.register(oid,entry.body,native_references.feature_ids(entry.docs[0]))
    for row in changes:
        if not row['_new'] and not row['kind'].endswith('Form'):
            compiled[row['object_id']]=compiler.content(request,row,objects)
    for oid,entry in compiled.items():reader.register(oid,entry.body,native_references.feature_ids(entry.docs[0]))
    for row in changes:
        if row['_new']:compiled[row['object_id']]=compiled_creation.finalize(request,row,compiled[row['object_id']])
    for row in sorted(changes,key=lambda item:item['_new']):
        oid=row['object_id']
        entry=compiled[oid] if oid in compiled else compiler.content(request,row,objects)
        docs,body=entry.docs,entry.body
        if row['_position'] is not None:docs[0][10]=s.atom(row['_position'])
        if not row['_new']:docs[0][12]=copy.deepcopy(objects[oid][0][12])
        for group in docs[0][12][1:]:
            children=[v for v in group[2:] if s.val(v) not in removed]
            group[1:]=[s.atom(len(children))]+children
        for key,record in row['_new_children'].items():
            cls=compiled[key].docs[0][2];groups=docs[0][12]
            group=next((item for item in groups[1:] if s.val(item[0])==s.val(cls)),None)
            if group is None:group=[cls,s.atom(0)];groups.append(group);groups[0]=s.atom(len(groups)-1)
            group.append(s.atom(key));group[1]=s.atom(len(group)-2)
        if row['_new']:
            local=base64.b64decode(s.val(docs[0][8]),validate=True);original=local
        else:
            frame=contexts.complete_frame(request, oid, objects)
            docs[0][15:17]=copy.deepcopy(frame.saved[0][15:17]);docs[1]=copy.deepcopy(frame.saved[1])
            original=contexts.complete_original(request, oid, frame.metadata);local=packets.content_version(body)
        if oid in renamed_ids:
            docs[0][9]=projected[oid][0][9];docs[0][15]=projected[oid][0][15]
        if oid in graph_only:
            import compiled_dependencies

            if entry.streams or body!=compiler.before[oid]:raise ValueError('Retained appearance content changed: '+oid)
            compiled_dependencies.verify_appearance_graph(oid,s.metadata_relations(objects[oid][0][14]),
                                                          docs[0][14],graph_only[oid])
        packets.commit_metadata(docs[0],original,local)
        changed[oid]=entry
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
    targets=set(removed)
    for oid in removed:targets.update(s.val(key) for key in objects[oid][0][13][1:])
    for oid,entry in changed.items():
        if oid not in objects:continue
        targets.update({s.val(key) for key in objects[oid][0][13][1:]}-{s.val(key) for key in entry.docs[0][13][1:]})
    kept={oid:docs for oid,docs in objects.items() if oid not in removed}
    for oid,entry in changed.items():kept[oid]=entry.docs
    root_owned={oid for oid in changed.keys() & objects.keys() if s.val(objects[oid][0][4])!=s.ZERO}
    reordered_parents={inventory[oid]['parent_id'] for oid in order_changes}
    if not reordered_parents<=changed.keys():
        raise ValueError('Stored collection reorder requires the updated parent in the packet')
    collection_proofs={}
    for row in changes:
        parent=row['object_id']
        if not row['_new_children'] and not row['_removed_children'] and parent not in reordered_parents:continue
        groups=request['_compiled_types'].facts(parent).children
        if any(positions.get(child)!=position for children in groups.values() for position,child in enumerate(children)):
            raise ValueError('Compiled child order differs from complete XML: '+parent)
        if parent in objects:
            previous=request['_source_types'].facts(parent).children
            descriptor=metadata_context.child_groups(objects[parent][0])
            for cls,before in previous.items():
                after=groups.get(cls,())
                if list(before)!=list(after):
                    metadata_context.verify_collection_positions(before,after,objects,
                        descriptor=descriptor.get(cls),root=root_id)
            kept[parent][0][12]=metadata_context.reconcile_children(objects[parent][0],previous,groups)
        else:kept[parent][0][12]=metadata_context.children_row(groups)
        collection_proofs[parent]=metadata_context.child_group_proof(kept[parent][0],groups)
    for oid in root_owned:
        target_name=request['_compiled_types'].facts(oid).name if oid in renamed_ids else None
        compiled_metadata.verify_retained_binding(oid,objects[oid][0],kept,target_name=target_name,
                                                  target_position=positions.get(oid) if oid in position_changes else None)
    for oid in removed:
        if s.val(objects[oid][0][4])==s.ZERO:continue
        frame=contexts.complete_frame(request, oid, objects)
        compiled_metadata.verify_update_owner(frame,oid,objects,root_id,request['platform'],compiler.before.get)
        compiled_metadata.verify_deleted_binding(oid,frame.metadata,kept,changed,removed)
    for oid,docs in kept.items():
        if targets & s.metadata_relations(docs[0][14]).keys():raise ValueError('Final configuration has incoming deletion references from '+oid)
        if oid in changed and targets & compiled_graph.atoms(s.Parser(changed[oid].body.decode('utf-8-sig')).documents()):
            raise ValueError('Deleted feature remains in final object body')
    import external_dependencies
    external_dependencies.validate(request,objects,removed,targets,changed,compiled_image=compiler.after)
    descriptor_only = (renamed_ids&changed.keys())-compiler.delta.objects.keys()-position_changes
    implicit = compiled_metadata.implicit_owner_forms(
        (oid for oid in descriptor_only if not changed[oid].streams and compiler.before[oid]==compiler.after[oid]),
        objects,kept,compiler.delta.objects.keys()&changed.keys(),source_descriptors)
    retained_form_verification = [
        compiled_metadata.implicit_form_proof(objects[oid][0], s.val(kept[oid][0][15]), changed[oid].body)
        for oid in sorted(implicit)]
    for oid in implicit:
        changed.pop(oid)
        kept[oid]=objects[oid]
    externals=[row for row in externals if row['object_id'] not in implicit]
    deleted=[]
    for oid in plan['removed_ids']:
        m=objects[oid][0]
        original=contexts.complete_original(request, oid, m)
        local=packets.descriptor_version(m,8)
        deleted.append(packets.description(m,original,local))
    descriptions,requested=packets.project_request(kept,changed,deleted=deleted,omitted=implicit)
    for field in ('target','baseline'):
        directory=request['directory' if field=='target' else 'baseline_directory']
        if export.fingerprint(export.index_files(directory))!=plan[field+'_fingerprint']:
            raise ValueError('Export changed during compilation')
    root_id=next(oid for oid,row in inventory.items() if row['kind']=='Configuration')
    # The compiler has verified the complete target XML. Version may be
    # intentionally empty; do not substitute an older history label for it.
    version_code=inventory[root_id]['node'].findtext(export.Q+'Properties/'+export.Q+'Version') or ''
    records=(entry.packet_record() for entry in changed.values())
    fields,payload=packets.preparation_payload(final_graph(objects,kept,list(changed),removed,plan['new_ids']),
                                               records,request.get('packet_output'),enforce_limit=False)
    source_ids=((changed.keys()|removed|implicit.keys())&objects.keys())|({root_id} if plan['new_ids'] else set())
    fields.update(repository_metadata.source_revision_fields(objects[oid][0] for oid in source_ids))
    result=dict(**fields,descriptions=descriptions,requested=requested,removed_ids=plan['removed_ids'],
                changed_ids=[oid for oid in changed if oid in objects],new_ids=plan['new_ids'],version_code=version_code,version_code_resolved=True,externals=externals,repository=request['repository'],platform=request['platform'],repository_version=request['repository_version'])
    result.update(compiled_metadata.implicit_form_report(implicit))
    if retained_form_verification:result['retained_form_verification']=retained_form_verification
    if compiler.native_file_changes:result['native_file_changes']=compiler.native_file_changes
    if compiler.projected_reference_files:result['projected_reference_files']=sorted(compiler.projected_reference_files)
    if compiler.supplied_form_records:result['supplied_form_records']=compiler.supplied_form_records
    if compiler.supplied_resource_records:result['supplied_resource_records']=compiler.supplied_resource_records
    result.update(compiler.external_body_report)
    if compiler.created_external_branches:result['created_external_branches']=compiler.created_external_branches
    if compiler.compiled_information_index_records:
        result['compiled_information_index_records']=compiler.compiled_information_index_records
    if compiler.supplied_external_functions:result['supplied_external_functions']=compiler.supplied_external_functions
    if compiler.compiled_external_functions:result['compiled_external_functions']=compiler.compiled_external_functions
    for field in ('module_removals','root_resource_removals'):
        if field in plan:result[field]=plan[field]
    if request.get('cached_version_source'):
        sources=[]
        for oid in result['changed_ids']+result['removed_ids']:
            m=objects[oid][0]
            description=packets.description(m, contexts.complete_original(request, oid, m), packets.descriptor_version(m, 8))
            sources.append(dict(description, version_number=int(s.val(m[5])), self_version_number=int(s.val(m[6]))))
        result['source_descriptions']=sources
    result['verification']=[entry.verification() for entry in changed.values()]
    for proof in result['verification']:
        oid=proof['id'];header=kept[oid][0]
        prior=objects[oid][0] if oid in objects else None
        features=native_references.feature_ids(header)
        relations=s.metadata_relations(header[14])
        if prior is None or features!=native_references.feature_ids(prior):
            proof['features']=sorted(features)
        if oid in collection_proofs or oid in position_only or prior is None or relations!=s.metadata_relations(prior[14]):
            proof['relations']=relations
        if oid in root_owned or oid in position_changes:
            proof.update(parent_id=s.val(header[3]),owner_id=s.val(header[4]),position=int(s.val(header[10])))
        if oid in collection_proofs:
            proof.update(class_id=s.val(header[2]),metadata_kind=inventory[oid]['kind'],**collection_proofs[oid])
        if oid in renamed_ids:
            proof.update(metadata_name=s.val(header[9]),descriptor=s.val(header[15]))
    if request.get('baseline_update'):
        import repository_baseline
        obsolete={name:proof['sha256'] for name,proof in plan.get('obsolete_template_files',{}).items()}
        result['baseline_update']=repository_baseline.register(request,changed,payload,removed,
            standalone=compiler.standalone_exchange,obsolete_template_files=obsolete,
            obsolete_resource_files=plan.get('obsolete_resource_files'),
            projected_reference_files=compiler.projected_reference_files)
    return result


def run(request):
    if request.get('mode')=='plan':return prepare(request)[0]
    return serialize(request)


if __name__=='__main__':
    from serializer_cli import run as cli
    cli(run)
