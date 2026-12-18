"""Prepare one commit packet from verified native changes of an extension."""
import copy
import hashlib
from dataclasses import dataclass

from crs_tools.changes import compiled_metadata
from crs_tools.exports import configuration_export
from crs_tools.changes import extension_image
from crs_tools.changes import extension_identity_projection
from crs_tools.changes import extension_lifecycle
from crs_tools.changes import extension_properties
from crs_tools.changes import extension_property_states
from crs_tools.changes import extension_resource_relations
from crs_tools.repository import external_data
from crs_tools.changes import external_dependencies
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.changes import module_commit
from crs_tools.formats import module_stream
from crs_tools.metadata import native_commands
from crs_tools.metadata import native_configuration_reader
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import native_references
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.changes import packet_builder
from crs_tools.repository import repository_metadata
from crs_tools.changes import xml_compare


@dataclass(frozen=True)
class ModuleInventoryEdit:
    path: str
    declaration: bytes
    source: bytes
    add: bool
    update: bool = False


def changed_files(before, after, changes, bindings, *, object_records=(), resource_streams=(), unchanged_source_streams=(),
                  rebound_bodies=(), renamed_command_modules=None, reused_command_modules=None, lifecycle_owners=(),
                  projected_reference_files=(), renames=None, reference_bodies=()):
    """Tie both directions of the XML diff to the verified native delta."""
    paths={name for name in before.keys() | after.keys()
           if not configuration_export.file_equal(name,before,after)}
    added,removed=set(changes['added']),set(changes['removed'])
    resource_owners={key.partition('.')[0] for key in added|removed
                     if resource_streams and resource_streams.get(key)=='RawBinary'}
    if any('.' not in key for key in (added | removed)-set(object_records)):
        raise ValueError('Extension preparation cannot add or remove stored objects')
    names=set(changes['changed']) | added | removed
    renames=renames or {}
    if not renames and bool(paths)!=bool(names):
        raise ValueError('Extension XML and native changes disagree')
    renamed_command_modules=renamed_command_modules or {}
    reused_command_modules=reused_command_modules or {}
    explained=set(projected_reference_files)
    for path,(old,new) in reused_command_modules.items():
        location=native_streams.module_source_path(path)
        if (not location or not location[2] or old==new or path not in before or path not in after
                or path in explained):
            raise ValueError('Invalid reoccupied command module path: '+path)
        for side,key,events in ((0,old,removed),(1,new,added)):
            if key in events:
                if bindings.get(key)!=[path]:
                    raise ValueError('Reoccupied command module differs from its export: '+key)
            elif key not in renamed_command_modules or renamed_command_modules[key][side]!=path:
                raise ValueError('Reoccupied command module has no verified transition: '+key)
        paths.add(path)
    for key,(old,new) in renamed_command_modules.items():
        if old not in before or new not in after or key in added or key in removed:
            raise ValueError('Renamed command module is not present in both snapshots: '+key)
        edited=not configuration_export.file_equal(new,before,after,before_name=old)
        if edited!=(key in names) or (edited and bindings.get(key)!=[new]):
            raise ValueError('Renamed command module disagrees with its native delta: '+key)
        # Both endpoints may be occupied by different commands in the other snapshot.
        if old not in after:
            explained.add(old)
        paths.add(new)
        if not edited:
            explained.add(new)
    bodies={}
    modules={}
    module_paths=set()
    for key in sorted(names):
        selected=paths.intersection(bindings[key])
        for path in selected & reused_command_modules.keys():
            previous,current=reused_command_modules[path]
            if key!=(previous if key in removed else current):
                raise ValueError('Competing command module binding: '+path)
        if key in renames:
            path=renames[key]['path']
            if bindings[key]!=[path] or path not in before or path not in after:
                raise ValueError('Renamed extension object requires a verified whole declaration: '+key)
            bodies[key]=before[path],after[path]
            explained.update(selected)
            continue
        if key in object_records:
            explained.update(selected)
            continue
        if key in unchanged_source_streams and not selected:
            continue
        if (key in rebound_bodies or key in lifecycle_owners or key in reference_bodies or key in resource_owners) and not selected:
            path,=bindings[key]
            if '.' in key or not path.endswith('.xml') or path not in before or path not in after:
                raise ValueError('Extension body change requires a whole declaration: '+key)
            bodies[key]=before[path],after[path]
            continue
        if not selected:
            raise ValueError('Extension native change has no changed XML or BSL file: '+key)
        if key in resource_streams:
            explained.update(selected)
            continue
        if (selected & module_paths)-reused_command_modules.keys():
            raise ValueError('Extension module inventory file has competing native bindings: '+key)
        location=native_streams.module_source_path(next(iter(selected))) if len(selected)==1 and '.' in key else None
        embedded=location is not None and location[2] is not None
        if key in added or key in removed or embedded:
            if len(selected)!=1:
                raise ValueError('Extension module inventory change requires one BSL file: '+key)
            path,=selected
            add=key in added
            update=key not in added and key not in removed
            previous_path=renamed_command_modules[key][0] if key in renamed_command_modules else path
            current=key not in removed
            reused=path in reused_command_modules
            if (location is None or location[1]==native_streams.FORM_MODULE_SUFFIX.lstrip('/')
                    or (not reused and (previous_path in before,path in after)!=(not add,current))):
                raise ValueError('Extension module file inventory differs from the native delta: '+path)
            owner=location[0]
            if owner not in before or owner not in after:
                raise ValueError('Extension module requires an existing owner declaration: '+path)
            if path in explained and not reused:
                raise ValueError('Extension module inventory file has competing native bindings: '+path)
            module_paths.add(path)
            files=after if current else before
            modules[key]=ModuleInventoryEdit(path,files[owner],files[path],add,update)
        explained.update(selected)
        if '.' not in key:
            if len(selected)!=1:
                raise ValueError('Extension body requires one whole changed declaration: '+key)
            path,=selected
            if not path.endswith('.xml') or path not in before or path not in after:
                raise ValueError('Extension body requires an existing whole XML declaration: '+key)
            bodies[key]=before[path],after[path]
    if paths!=explained:
        raise ValueError('Extension XML edits have no changed native record: '+', '.join(sorted(paths-explained)[:20]))
    return bodies,modules


def verify_module_inventory_edit(oid,kind,name,metadata,edit,raw,*,body=None,platform=None,owner_name=None):
    prefix,_,suffix=name.partition('.')
    declaration_path,_,inline_name=native_streams.module_source_path(edit.path)
    parent_name=owner_name or native.val(metadata[9])
    _,_,node=extension_properties.declaration(edit.declaration,oid,kind,parent_name)
    owners=native_asset_owners.asset_owners({oid:dict(kind=metadata_structure.xml_name(kind),path=declaration_path,node=node)})
    owner=owners.get(prefix)
    route=None if owner is None else native_streams.routes(owner['kind']).get('.'+suffix)
    if (owner is None or owner['object_id']!=oid or route is None or route['codec']!='Module'
            or native_streams.export_path(owner,route)!=edit.path):
        raise ValueError('Extension module path differs from its native owner or slot: '+edit.path)
    if inline_name is not None:
        if body is None or kind not in native_commands.owner_profiles():
            raise ValueError('Missing verified inline command owner: '+edit.path)
        documents=native.Parser(body.decode('utf-8-sig')).documents()
        commands=native_commands.owner_names(documents,oid,parent_name,kind,platform)
        layout=native_object_profiles.layout(native_commands.owner_profiles()[kind],platform)
        if commands.get(prefix)!=inline_name or native_commands.streams(documents[0],layout).get(prefix)!=name:
            raise ValueError('Extension module differs from its verified inline command: '+edit.path)
    if not xml_compare.file_equal(edit.path,module_commit.source_text(raw).encode('utf-8'),edit.source):
        raise ValueError('Extension native module differs from its whole BSL file: '+edit.path)
    companions=module_stream.module_companions(raw)
    if edit.add and not module_stream.default_module_companions(companions):
        raise ValueError('New extension module has unsupported companion records: '+edit.path)


def verify_stream_changes(oid, kind, before, after, *, body=None, checked_relations=False, resource_streams=()):
    roles=native_streams.roles(kind,oid,after)
    for name,role in roles.items():
        if name in resource_streams:
            continue
        if role=='module':
            module_stream.verify_companions(before[name],after[name])
            continue
        if role=='template-content':
            template_type=extension_lifecycle.verify_template_body(kind,body)
            if template_type in extension_resource_relations.STRUCTURED_TEMPLATES and not checked_relations:
                raise ValueError('Missing verified extension template relations: '+name)
            continue
        if role=='web-service-definition' or (kind in ('CommonPicture','ScheduledJob') and name==oid+'.0'):
            continue  # The complete resource was verified during CFE export.
        if role in ('rights','command-interface','style') and checked_relations:
            continue
        if role!='managed-form':
            raise ValueError('Unsupported extension stream change: '+name)
        if not checked_relations and external_dependencies.form_ids(before[name])!=external_dependencies.form_ids(after[name]):
            raise ValueError('Extension form references changed: '+name)


def verify_stream_group(oid,kind,metadata,body,platform,before,after,resource_streams,module_inventory,
                        *,checked_relations=False,previous_body=None,owner_name=None):
    """Apply the same native slot, companion and relation checks in both scope sizes."""
    routes=native_streams.routes(kind)
    streams=before.keys()|after.keys()
    verified=set()
    for name in streams&resource_streams.keys():
        owner,_,suffix=name.partition('.')
        codec=resource_streams[name]
        if owner!=oid or routes.get('.'+suffix,{}).get('codec')!=codec:
            raise ValueError('Verified extension resource does not match the repository owner or native slot: '+name)
        if codec in ('Help','Predefined','Flowchart','RawBinary'):
            verified.add(name)
    for name in streams & module_inventory.keys():
        edit=module_inventory[name]
        current=edit.add or edit.update
        verify_module_inventory_edit(oid,kind,name,metadata,edit,(after if current else before)[name],
                                     body=body if current else previous_body,platform=platform,owner_name=owner_name)
        if edit.update:
            module_stream.verify_companions(before[name],after[name])
    verify_stream_changes(oid,kind,before,{name:after[name] for name in after.keys()-module_inventory.keys()},
                          body=body,checked_relations=checked_relations,resource_streams=verified)


def _registered_language_positions(binding, platform):
    root = binding.root_id
    (_, _, packed, _), = external_data.iter_native(binding.index, {root}, stream_filter=lambda *_:False)
    documents = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
    collections = native_configuration_reader.stored_collections(documents, root, platform, include_extension=True)
    return {oid: index for index, oid in enumerate(collections.get(metadata_identifiers.class_id('Language'), ()))}


def prepare(binding, candidate, image, changed, *, repository, version, platform, configuration_version, output,
            body_files=None, module_inventory=None, lifecycle=None, stream_relations=None,
             body_edits=None, graph_objects=None, resource_streams=None, renames=None):
    body_files=body_files or {}
    module_inventory=module_inventory or {}
    stream_relations=stream_relations or {}
    body_edits=body_edits or {}
    renames=renames or {}
    resource_streams=resource_streams or {}
    relation_updates={**stream_relations,**{oid:edit.relations for oid,edit in body_edits.items()}}
    removed={name for name,edit in module_inventory.items() if not (edit.add or edit.update)}
    removed.update(name for name in resource_streams if name not in image.records)
    if lifecycle is not None:
        removed.update(key for key in lifecycle.records if key in binding.records)
    object_records=lifecycle.records if lifecycle is not None else set()
    inline_owners={key:oid for oid,(before,after) in (lifecycle.inline_edits if lifecycle else {}).items()
                   for key in set(after)-set(before)}
    by_owner={}
    for name in changed:
        if name in object_records:
            continue
        if '.' not in name:
            if name not in body_files:
                raise ValueError('Extension body has no reviewed declaration: '+name)
            by_owner.setdefault(name,set())
            continue
        if (name in module_inventory and module_inventory[name].add
                or name in resource_streams and name not in binding.records):
            prefix=name.partition('.')[0]
            oid=binding.owners.get(prefix)
            if oid is None and name in module_inventory and native_streams.module_source_path(module_inventory[name].path)[2]:
                oid=inline_owners.get(prefix)
            if oid is None or name in binding.records:
                raise ValueError('New extension stream lacks a verified empty native slot: '+name)
        else:
            oid=binding.records[name]['object_id']
        by_owner.setdefault(oid,set()).add(name)
    if lifecycle is not None:
        for oid in lifecycle.positions:
            by_owner.setdefault(oid,set())
    language_positions=lifecycle.requested_language_positions if lifecycle is not None else {}
    for oid in language_positions.keys() & relation_updates.keys():
        by_owner.setdefault(oid,set())
    retained_languages=language_positions.keys()-by_owner.keys()
    retained_proofs=[]
    for oid,saved,packed,_ in external_data.iter_native(binding.index,retained_languages,stream_filter=lambda *_:False):
        metadata=saved[0]
        source=source_description(metadata)
        retained_proofs.append(dict(id=oid,original=source['original'],local=source['local'],
            version=source['version'],own_version=source['own_version'],
            body_sha256=hashlib.sha256(native.inflate(packed)).hexdigest(),
            streams=[dict(name=name,version=version) for name,version in repository_metadata.stream_versions(metadata).items()]))

    all_payloads=dict(extension_image.read_packed(candidate,image,set(changed)-removed))
    originals={}
    updated={}
    sources=[]
    externals=[]
    proofs=[]
    records=[]
    root_body=None
    source_language_positions=None
    for oid,saved,source_packed,previous in external_data.iter_native(
            binding.index,set(by_owner),stream_filter=lambda owner,name:name in by_owner[owner]):
        metadata=saved[0]
        kind=metadata_identifiers.class_labels().get(native.val(metadata[2]))
        if kind is None:
            raise ValueError('Unsupported extension owner class: '+oid)
        body_packed=all_payloads.pop(oid,source_packed)
        body=native.inflate(body_packed)
        source_body=body if body_packed is source_packed else native.inflate(source_packed)
        collection=lifecycle.collections.get(oid) if lifecycle is not None else None
        inline_ids=None
        renamed_to=None
        body_name=native.val(metadata[9])
        verify_body=oid in body_files
        projected_body=source_body
        edit=body_edits.get(oid)
        streams=by_owner[oid]
        if oid in renames:
            projection=renames[oid]
            if projection['old_name']!=body_name:
                raise ValueError('Projected object name differs from the original repository descriptor: '+oid)
            renamed_to=projection['name']
            projected_body=extension_identity_projection.change_name(source_body,oid,body_name,renamed_to)
            body_name=renamed_to
            verify_body=collection is not None or not xml_compare.file_equal(projection['path'],*body_files[oid])
            if not verify_body and projected_body!=body:
                raise ValueError('Renamed extension object body differs beyond its projected name: '+oid)
        if collection is not None and collection.adopted_target is not None:
            if not verify_body:
                raise ValueError('Cannot combine adopted owner changes with child registration: '+oid)
            compiled_body=body
            body,projected_body=collection.retain_owner_body(projected_body,compiled_body,oid,platform)
            before_xml,after_xml=body_files[oid]
            if kind in extension_properties.ADOPTED_INLINE_DATA_COLLECTIONS:
                body=extension_properties.install_adopted_inline_data(
                    body,compiled_body,before_xml,after_xml,oid,kind,body_name,platform,
                    compiled_xml=after_xml,required=False)
            if kind=='Table':
                from crs_tools.changes import extension_grouped_properties

                body=extension_grouped_properties.transfer_field_presentations(
                    body,compiled_body,before_xml,after_xml,platform)
            if edit is not None:
                targets=extension_property_states.REFERENCE_TARGETS.get(kind,{})
                content_edit=kind=='Subsystem' and edit.masked_fields=={'Content'} and not edit.assignments
                verified_assignments=not edit.masked_fields and edit.assignments.keys()<=targets.keys()
                if edit.rebound or not (content_edit or verified_assignments):
                    raise ValueError('Cannot combine adopted owner changes with child registration: '+oid)
                if edit.assignments:
                    body=extension_property_states.transfer_assignments(body,compiled_body,oid,kind,edit.assignments)
            body=extension_properties.transfer_common_properties(
                body,compiled_body,before_xml,after_xml,oid,kind,body_name)
            body_packed=native.compress(body)
        if verify_body:
            assignments=dict(collection.roles) if collection is not None else {}
            if edit is not None:
                assignments.update(edit.assignments)
            if edit is None or not edit.rebound:
                package=oid+'.0'
                presence=(package in binding.records,package in image.records)
                package_edit=presence if (package in streams and resource_streams.get(package)=='RawBinary'
                                          and presence[0]!=presence[1]) else None
                inline_ids=extension_properties.verify(*body_files[oid],projected_body,body,oid,
                    body_name,kind,platform,
                    collections=collection.classes if collection is not None else None,
                    assignments=assignments,masked_fields=edit.masked_fields if edit is not None else (),
                    package_presence=package_edit)
        packed={name:all_payloads.pop(name) for name in streams-removed}
        before={name:native.inflate(blob) for name,blob in previous.items()}
        after={name:native.inflate(blob) for name,blob in packed.items()}
        verify_stream_group(oid,kind,metadata,body,platform,before,after,resource_streams,module_inventory,
                            checked_relations=oid in stream_relations,previous_body=projected_body,owner_name=body_name)
        after.update(dict.fromkeys(streams & removed))
        docs=copy.deepcopy(saved)
        if renamed_to is not None:
            docs[0][9]=native.atom(renamed_to,True)
        if inline_ids is not None:
            old_values,new_values=inline_ids
            old_ids,new_ids=set(old_values),set(new_values)
            if not old_ids<=native_references.feature_ids(metadata):
                raise ValueError('Extension source inline identities differ from the repository features: '+oid)
            if old_ids!=new_ids:
                if lifecycle is None or lifecycle.inline_edits.get(oid)!=inline_ids:
                    raise ValueError('Extension inline edits differ from the reviewed lifecycle: '+oid)
                remaining=[atom for atom in docs[0][13][1:] if native.val(atom) not in old_ids-new_ids]
                remaining.extend(native.atom(value) for value in new_values if value not in old_ids)
                docs[0][13]=[native.atom(len(remaining)),*remaining]
        if oid in relation_updates:
            docs[0][14]=relation_updates[oid]
        collection_proof={}
        if lifecycle is not None and oid==lifecycle.root:
            root_body=body
        if collection is not None:
            collection_proof=collection.apply(source_body,body,docs[0])
        position=language_positions.get(oid)
        if position is None and lifecycle is not None:
            position=lifecycle.positions.get(oid)
        if kind=='Language' and position is None:
            if source_language_positions is None:
                source_language_positions=_registered_language_positions(binding,platform)
            if native.val(metadata[3])!=binding.root_id or oid not in source_language_positions:
                raise ValueError('Extension language is absent from the verified root registration: '+oid)
            position=source_language_positions[oid]
        if position is not None:
            docs[0][10]=native.atom(position)
        content=native_content.compiled_stream_updates(docs,saved,body,oid,after,
                                                       packed_versions=True,packed_updates=packed,platform=platform)
        if renames:
            target = graph_objects[oid][0]
            if native.val(target[9]) != body_name:
                raise ValueError('Projected extension name differs from the target body: '+oid)
            compiled_metadata.apply_projected_identity(docs[0], target)
        original=repository_metadata.version_bytes(metadata,7)
        sources.append(source_description(metadata))
        position_only=position is not None and oid not in body_files and oid not in relation_updates and not streams
        if kind=='Language' and position_only:
            local=repository_metadata.version_bytes(metadata,8)
        else:
            local=packet_builder.content_version(body)
        packet_builder.commit_metadata(docs[0],original,local)
        originals[oid]=saved
        updated[oid]=docs
        proof=content.verification()
        if renamed_to is not None:
            proof['metadata_name']=renamed_to
        if native.val(docs[0][15]) != native.val(metadata[15]):
            proof['descriptor'] = native.val(docs[0][15])
        if oid in body_files or oid in relation_updates:
            proof.update(features=[native.val(value) for value in docs[0][13][1:]],
                         relations=native.metadata_relations(docs[0][14]))
        if collection_proof:
            proof.update(class_id=native.val(metadata[2]),metadata_kind=collection.kind,**collection_proof)
            if retained_languages and oid==lifecycle.root:
                proof['unordered_children']=[collection.classes['Language']]
        if position is not None:
            proof['position']=position
        proofs.append(proof)
        externals.extend(dict(object_id=oid,**row) for row in content.externals)
        records.append(content.packet_record(packed_body=body_packed))

    changed_ids=list(updated)
    created_ids=[]
    removed_ids=[]
    if lifecycle is not None:
        originals=lifecycle.objects
        removed_ids=sorted(lifecycle.removed)
        created_ids=sorted(lifecycle.created,key=lambda oid:(lifecycle.target[oid]['path'].count('/'),oid))
        for oid in removed_ids:
            source=source_description(originals[oid][0])
            sources.append(source)
        for oid,content in lifecycle.creations(created_ids,all_payloads,root_body,platform,candidate,image,
                                               renames=renames, projected=graph_objects if renames else None):
            docs=content.docs
            metadata=docs[0]
            updated[oid]=docs
            proof=dict(content.verification(),
                parent_id=native.val(metadata[3]),owner_id=native.val(metadata[4]),position=int(native.val(metadata[10])),
                metadata_name=native.val(metadata[9]),
                features=[native.val(value) for value in metadata[13][1:]],
                relations=native.metadata_relations(metadata[14]))
            if native.val(metadata[12][0])!='0':
                proof.update(class_id=native.val(metadata[2]),metadata_kind=lifecycle.target[oid]['kind'],
                             children=metadata_context.child_groups(metadata))
            proofs.append(proof)
            externals.extend(dict(object_id=oid,**row) for row in content.externals)
            records.append(content.packet_record(packed_body=all_payloads[oid]))
    # A renamed declaration can retain children and relations whose descriptors are required in the graph.
    if lifecycle is not None or relation_updates or renames:
        originals=graph_objects if graph_objects is not None else originals
        order=sorted(originals.keys() | updated.keys())
        removed=set(removed_ids)
        kept={oid:updated[oid] if oid in updated else originals[oid] for oid in order if oid not in removed}
        for oid in retained_languages:
            header,*tail=kept[oid]
            header=list(header)
            header[10]=native.atom(language_positions[oid])
            kept[oid]=[header,*tail]
        deleted=[packet_builder.describe_header(originals[oid][0]) for oid in removed_ids]
    else:
        kept=updated
        order=None
        deleted=()
    written=changed_ids+created_ids
    descriptions,requested=packet_builder.project_request(kept,written,deleted=deleted,order=order)
    if lifecycle is not None:
        lifecycle.verify_final_relations(kept)
        lifecycle.verify_inline_references(candidate,image)
    graph=packet_builder.final_graph(originals,kept,written,set(removed_ids),created_ids,
                                         requested_only=sorted(retained_languages))
    fields,_=packet_builder.preparation_payload(graph,records,output)
    dto=dict(**fields,source_metadata_revision=6,repository=repository,repository_version=version,platform=platform,
                changed_ids=changed_ids,new_ids=created_ids,removed_ids=removed_ids,
                version_code=configuration_version,version_code_resolved=True,descriptions=descriptions,
                requested=requested,verification=proofs,externals=externals)
    if retained_proofs:
        dto['retained_language_verification']=retained_proofs
    return dto,sources


def source_description(metadata):
    return dict(packet_builder.describe_header(metadata),version=int(native.val(metadata[5])),
                own_version=int(native.val(metadata[6])),deleted=False)
