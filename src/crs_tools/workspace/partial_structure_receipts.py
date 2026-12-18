"""Authenticate lifecycle receipts and project their exact coverage changes."""
import copy
import os
from pathlib import Path

from crs_tools.formats import cf_records
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import object_resources
from crs_tools.build import partial_structure_preparation
from crs_tools.workspace import baseline_reader as baseline
from crs_tools.changes import partial_resource_files
from crs_tools.exports import partial_vendor_support
from crs_tools.changes.packet_builder import payload_digest
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits as limits
from crs_tools.repository import repository_metadata


def retained_appearance_links(review,coverage,structure,frozen,source,compiled,ordinary):
    removed={oid for oid in review['removed_ids']
             if (coverage['objects'][oid]['definition'] or {}).get('kind')=='StyleItem'}
    added={oid for oid in review['new_ids'] if review['new_objects'][oid]['definition']['kind']=='StyleItem'}
    if not removed or not added:return {}
    owners={}
    for key in review.get('retargeted_streams',{}):
        entry=coverage['entries'].get(key)
        if entry is None or entry['owner_id'] in ordinary:continue
        oid=entry['owner_id']
        definition=coverage['objects'].get(oid,{}).get('definition')
        if definition and definition['kind'] in ('CommonTemplate','Template'):owners[key]=oid
    if not owners:return {}
    records={oid:partial_structure_preparation.record(coverage,oid,frozen) for oid in removed}
    declarations={structure['data']['objects'][oid]['definition']['path'] for oid in added|set(owners.values())}
    targets=object_resources.xml_records({name:structure['files'][name] for name in declarations})
    keys=owners.keys()|set(owners.values())
    return partial_resource_files.unchanged_appearance_retargets(records,targets,structure['files'],owners,
        cf_records.read_records(source,keys),cf_records.read_records(compiled,keys),removed,added)


def register(request,dto,payload,review):
    from crs_tools.workspace import partial_receipt_store as receipts
    directory=Path(request['compilation_directory']).resolve()
    if (review.get('has_changes') is not True or dto['review']['compilation_sha256']!=request['review_sha256']
            or dto['review']['packet_sha256']!=payload_digest(payload)):
        raise ValueError('Stored lifecycle packet differs from reviewed compilation')
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        basis=baseline.read(cache.directory);state,cf=cache.load_state()
        if (basis.get('kind')!='partial' or basis['baseline_id']!=review['baseline_id'] or basis['cache_generation']!=state['generation']
                or state['generation']!=review['cache_generation'] or state['cf_sha256']!=review['source_cf_sha256']):
            raise ValueError('Stored lifecycle basis changed before saving receipt')
        if (limits.file_digest(cf.parent/'repository-state.json')!=review['source_state_sha256']
                or limits.file_digest(directory/'compiled.cf')!=review['compiled_cf_sha256']):raise ValueError('Stored lifecycle receipt source changed')
        coverage=partial.verify(Path(basis['manifest_file']).parent,basis)
        structure=partial_structure_preparation.reviewed_structure(review,coverage,Path(basis['baseline_directory']),directory/'submitted',source=cf)
        rows=receipts.submitted(directory/'submitted',review)
        control=partial_resource_files.root_control_paths(structure['plan'])
        rows={name:row for name,row in rows.items() if name not in control}
        new=set(review['new_ids']);removed=set(review['removed_ids']);changed=set(review['changed_records'])
        positions=set(dto['review'].get('position_ids',()))
        relocated=set(dto['review'].get('relocated_ids',()))
        if not relocated<=review.get('relocated_objects',{}).keys()|review.get('opaque_relocations',{}).keys():
            raise ValueError('Stored lifecycle descriptor scope changed')
        added=set(review['added_records']);deleted=set(review['removed_records']);new_entries=review.get('new_entries')
        if not isinstance(new_entries,dict) or new_entries.keys()!=added:raise ValueError('Recompile stored lifecycle with native output coverage')
        lifecycle=review.get('resource_lifecycle',{})
        wanted={coverage['entries'][key]['owner_id'] for key in changed|lifecycle.get('removed_streams',{}).keys()}|positions|relocated
        wanted.update(row['owner_id'] for row in new_entries.values() if row['owner_id'] not in new)
        appearance=retained_appearance_links(review,coverage,structure,Path(basis['baseline_directory']),cf,directory/'compiled.cf',wanted)
        wanted.update(appearance)
        if (set(dto['new_ids'])!=new or set(dto['removed_ids'])!=removed or set(dto['changed_ids'])!=wanted
                or not positions<=coverage['objects'].keys()):raise ValueError('Stored lifecycle packet scope changed')
        targets=cf_records.read_records(directory/'compiled.cf',changed|added)
        support_delta=structure['plan'].get('vendor_support_delta')
        if dto['review'].get('vendor_support_delta')!=support_delta:
            raise ValueError('Vendor support packet differs from reviewed lifecycle')
        exchange=structure['plan'].get('standalone_exchange')
        if dto['review'].get('standalone_exchange')!=exchange:
            raise ValueError('Standalone exchange packet differs from reviewed lifecycle')
        retained_resources=structure['plan'].get('retained_root_resources')
        if dto['review'].get('retained_root_resources')!=retained_resources:
            raise ValueError('Retained root resources differ from reviewed lifecycle')
        if support_delta:
            bindings=structure['data']['vendor_support']
            partial_vendor_support.verify_transition(coverage,dict(bindings=bindings,delta=support_delta),rows,targets,
                added=added,changed=changed,removed=deleted)
            replacement={**support_delta['added'],**support_delta['changed']}
        else:
            replacement=partial_vendor_support.submitted_replacement(coverage,directory/'submitted',rows)
            partial_vendor_support.verify_replacement(coverage,replacement,changed,targets,removed=deleted)
        expected={key:value for key,value in state['entries'].items() if key not in repository_cache.SERVICE and key not in deleted}
        expected.update({key:repository_cache.digest(raw) for key,raw in targets.items()})
        objects={oid:copy.deepcopy(state['objects'][oid]) for oid in wanted}
        proofs={row['id']:row for row in dto['verification']};descriptions={row['id']:row for row in dto['descriptions']}
        if proofs.keys()!=wanted|new or descriptions.keys()!=wanted|new:raise ValueError('Stored lifecycle receipt proof coverage changed')
        for oid,pairs in appearance.items():
            links=proofs[oid]['relations']
            if pairs.keys() & links.keys() or any(links.get(new)!=0 for new in pairs.values()):
                raise ValueError('Stored appearance receipt differs from the verified style links')
        packed=dto.get('source_metadata_revision')==6
        for oid,row in descriptions.items():
            version=repository_metadata.cached_version(row['local'],packed=packed)
            if oid in new:
                identity=review['new_objects'][oid]
                if row['parent_id']!=identity['parent_id'] or identity['class_id'] not in (None,row['class_id']):raise ValueError('New stored lifecycle identity changed')
                objects[oid]=dict(class_id=row['class_id'],parent_id=row['parent_id'],local=version,externals={})
            else:
                if (row['class_id'],row['parent_id'])!=(objects[oid]['class_id'],objects[oid]['parent_id']):raise ValueError('Stored lifecycle source identity changed')
                objects[oid]['local']=version
                for key,route in lifecycle.get('removed_streams',{}).items():
                    if route['owner_id']==oid:
                        if key not in objects[oid]['externals']:raise ValueError('Deleted resource was not in source stream inventory')
                        objects[oid]['externals'].pop(key)
            if proofs[oid]['body_sha256']!=expected[oid]:raise ValueError('Stored lifecycle receipt body proof changed')
        sent=set();stream_names={oid:set() for oid in wanted|new}
        for row in dto['externals']:
            oid=row['object_id'];key=row['name'];action=row['action']
            if oid not in objects or action not in (0,1) or key in stream_names[oid]:raise ValueError('Invalid stored lifecycle stream proof')
            stream_names[oid].add(key);versions=objects[oid]['externals']
            value=repository_metadata.cached_version(row['version'],packed=packed)
            if action==0 and versions.get(key)!=value:raise ValueError('Preserved stored lifecycle stream version changed')
            if action==1:
                if key in replacement and versions.get(key)==value:
                    raise ValueError('Replacement vendor support kept its source version: '+key)
                sent.add(key);proof=next((p for p in proofs[oid]['streams'] if p['name']==key),{})
                if key not in targets or proof.get('sha256')!=expected[key]:raise ValueError('Stored lifecycle stream bytes differ from proof')
            versions[key]=value
        if sent!=(changed|added)-(wanted|new):raise ValueError('Stored lifecycle stream scope changed')
        for oid in objects:
            if stream_names[oid]!=set(objects[oid]['externals']):raise ValueError('Stored lifecycle receipt stream inventory changed')
        delta=dict(new_ids=sorted(new),removed_ids=sorted(removed),removed_records=sorted(deleted),new_entries=new_entries,
            new_objects={oid:dict(review['new_objects'][oid],class_id=objects[oid]['class_id'],local_version=objects[oid]['local'],
                entries=sorted([oid,*objects[oid]['externals']])) for oid in new},deleted_files=review['deleted_files'])
        if review.get('root_registrations'):delta['root_registrations']=review['root_registrations']
        for property_edit in ('root_default_roles','root_default_language','root_properties'):
            if review.get(property_edit):
                if dto['review'].get(property_edit)!=review[property_edit]:
                    raise ValueError('Root property packet differs from the reviewed native root plan: '+property_edit)
                delta[property_edit]=review[property_edit]
        if review.get('root_resource_removals'):delta['root_resource_removals']=review['root_resource_removals']
        if review.get('module_removals'):delta['module_removals']=review['module_removals']
        if exchange:delta['standalone_exchange']=exchange
        if retained_resources:delta['retained_root_resources']=retained_resources
        if review.get('resource_entries'):delta['resource_entries']=review['resource_entries']
        if lifecycle:delta['resource_lifecycle']=lifecycle
        if review.get('empty_template_moves'):delta['empty_template_moves']=review['empty_template_moves']
        if support_delta:
            delta['vendor_support_delta']=support_delta
            delta['vendor_support_bindings']=bindings
        if review.get('relocated_objects'):
            delta.update(relocated_objects=review['relocated_objects'],renamed_paths=review['renamed_paths'],relocated_entries=review['relocated_entries'])
        elif review.get('renamed_paths'):delta['renamed_paths']=review['renamed_paths']
        obsolete=set(structure['plan'].get('removed_resource_files',()))
        # A file list describes physical paths. The old member must also leave
        # the source inventory when a new member immediately reuses its path.
        if obsolete and delta.get('renamed_paths'):
            retired={old for old,new in delta['renamed_paths'].items() if new in obsolete and new not in rows}
            delta['deleted_files']=sorted(set(delta['deleted_files'])|retired)
        # A copied obsolete file under the new owner has no row in the old
        # workspace manifest. Bind it to the old bytes for guarded cleanup.
        if obsolete and lifecycle.get('replacement_streams') and delta.get('renamed_paths'):
            tracked={os.path.normcase(name) for name in coverage['files']}
            copies={}
            for key,route in lifecycle['replacement_streams'].items():
                if route['codec']!='Template':continue
                for name in coverage['entries'][key]['outputs']:
                    target=delta['renamed_paths'].get(name)
                    if target in obsolete and target not in rows and os.path.normcase(target) not in tracked:
                        copies[target]=coverage['files'][name]['sha256']
            if copies:delta['obsolete_workspace_files']=copies
        if structure['plan'].get('retire_resource_control'):
            name=partial_resource_files.ROOT_RESOURCE_PLAN
            delta.setdefault('obsolete_workspace_files',{})[name]=review['submitted_files'][name]['sha256']
        return receipts.store(request,dto,payload,review,rows,state,basis,cache,expected,objects,structure=delta)
