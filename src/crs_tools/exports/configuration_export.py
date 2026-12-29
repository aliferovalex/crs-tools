"""Plan complete hierarchical export changes against a version-bound baseline.

ConfigDumpInfo binds the source export to repository objects and streams. File
contents, not its potentially stale target versions, determine the change set.
"""
from crs_tools.repository import metadata_context
import re, uuid
from dataclasses import dataclass,field
from pathlib import Path
from xml.etree import ElementTree as E
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import metadata_structure as structure
from crs_tools.formats.xml_qnames import DUMP_INFO as D
from crs_tools.compiler import export_xml as preparation
from crs_tools.compiler.export_xml import form_xml, object_xml
from crs_tools.metadata import native_asset_owners, native_object_profiles as profiles
from crs_tools.repository import cf_versions
from crs_tools.repository.cf_versions import source_versions
from crs_tools.changes import xml_compare
from crs_tools.exports.configuration_inventory import (
    ExportFiles, bind_companions, complete_directory, file_equal, file_identity,
    fingerprint, index_files, inventory, relocated_files, require_complete_directory, runtime_kind,
)

Q=preparation.Q


def baseline_versions(raw,objects,bindings=(),*,root=None):
    if raw is None or b'<!DOCTYPE' in raw.upper():raise ValueError('Source export needs ConfigDumpInfo.xml')
    top=E.fromstring(raw)
    if top.tag!=D+'ConfigDumpInfo' or top.get('format')!='Hierarchical':raise ValueError('Only hierarchical source exports are supported')
    found={}
    for node in top.iter(D+'Metadata'):
        value=node.get('configVersion')
        if value is None:continue # Inline fields do not have separate repository bodies.
        oid=node.get('id')
        if not oid or oid in found or not re.fullmatch('[0-9a-fA-F]{40}',value):raise ValueError('Invalid source export version map')
        found[oid]=value.lower()
    from crs_tools.exports.export_snapshot import check_versions
    from crs_tools.exports.partial_vendor_support import permitted_version_gap
    permitted=permitted_version_gap(bindings) if bindings else set()
    expected=source_versions(objects)
    omitted={k for k in expected.keys()-found.keys() if k.endswith('.d')}
    if root and len(omitted)==1:
        # Planning can establish ownership, never the missing bytes. The compiler
        # independently binds these to the native source before any conversion.
        key,=omitted
        oid=root['id']
        owners=[k for k,docs in objects.items() for item in docs[0][11][1::2] if s.val(item)==key]
        owner=native_asset_owners.asset_owners({oid:root}).get(key[:-2])
        if (owners==[oid] and s.val(objects[oid][0][3])==s.ZERO and root['kind']=='Configuration'
                and owner and owner['kind']=='Configuration' and owner['object_id']==oid and key[:-2]!=oid):
            permitted.add(key)
    check_versions(found,expected,permitted,
                   error='Source export object/stream versions differ from the current repository')


def complete_inputs(request):
    return tuple(inventory(request[name],file_backed=True) for name in ('baseline_directory','directory'))


def complete_obsolete_template_files(old_files,old,target_files,target):
    """Prove clean copies from a replaced template in the complete XML tree."""
    kinds={'Template','CommonTemplate'}
    prior=native_asset_owners.routes({oid:row for oid,row in old.items() if row['kind'] in kinds},codecs={'Template'})
    future=native_asset_owners.routes({oid:row for oid,row in target.items() if row['kind'] in kinds},codecs={'Template'})
    obsolete={}
    for key in sorted(prior.keys()&future.keys()):
        before,after=prior[key],future[key]
        if (before['owner_id']!=after['owner_id'] or before['template_type']==after['template_type']
                or after['path'] not in target_files):continue
        oid=after['owner_id'];names=set(target[oid]['files'])
        for name,source in relocated_files(old[oid],target[oid]).items():
            if name not in names or not native_asset_owners.matches(before,source) or native_asset_owners.matches(after,name):continue
            expected=file_identity(old_files,source)
            if expected is None or expected!=file_identity(target_files,name):
                raise ValueError('Obsolete resource representation has competing local edits: '+name)
            obsolete[name]=dict(source=source,stream=key,sha256=expected[1])
    return obsolete


def without_obsolete_files(files,records,obsolete):
    if not obsolete:return files,records
    kept=files.keys()-obsolete.keys()
    files=files.select(kept) if isinstance(files,ExportFiles) else {name:files[name] for name in kept}
    return files,{oid:(row if obsolete.keys().isdisjoint(row['files']) else
                        dict(row,files=[name for name in row['files'] if name in kept]))
                  for oid,row in records.items()}


def confirmed_search_aliases(old_files,new_files,old,new,objects,source,platform,root_id):
    """Keep the original spelling of a verified calculation-register default."""
    if source is None or not Path(source).is_file():return set()
    from crs_tools.changes import calculation_register_search
    from crs_tools.formats import cf_records

    candidates={}
    for oid in old.keys()&new.keys():
        prior=old[oid];target=new[oid]
        path=prior['path']
        if (prior['kind']!='CalculationRegister' or target['kind']!=prior['kind']
                or path!=target['path'] or prior['name']!=target['name']
                or file_equal(path,old_files,new_files)):
            continue
        if calculation_register_search.equivalent_default(path,old_files[path],new_files[path],oid,prior['name']):
            candidates[oid]=path,prior['name']
    if not candidates:return set()
    records=cf_records.read_records(source,{'root','versions'}|candidates.keys())
    if cf_records.root_identity(records['root'])!=uuid.UUID(root_id):return set()
    versions=cf_versions.versions(records['versions'])
    return {path for oid,(path,name) in candidates.items() if versions.get(oid)==s.val(objects[oid][0][8])
            and calculation_register_search.from_native(records[oid],platform,oid,name)==calculation_register_search.DEFAULT}


@dataclass
class CommandModulePaths:
    """Track moves by key and path reuse by slot, both in source-to-target order."""
    moves: dict = field(default_factory=dict)
    reused: dict = field(default_factory=dict)

    def bindings(self,*,target):
        side=1 if target else 0
        by_key={key:paths[side] for key,paths in self.moves.items()}
        by_key.update((keys[side],path) for path,keys in self.reused.items())
        return by_key

    def replacements(self):
        return sorted(path for path,(old,new) in self.reused.items()
                      if old not in self.moves and new not in self.moves)


def replaced_object_paths(removed,created,before,after):
    """Intersect verified (owner, path) bindings only across retired and new identities."""
    if not removed or not created:return set()
    retired=set(removed);added=set(created)
    if not retired.isdisjoint(added):
        raise ValueError('A retained object cannot replace itself')
    paths={name for oid,name in before if oid in retired}
    return {name for oid,name in after if oid in added and name in paths}


def command_module_paths(before,after):
    """Pair BSL files by stream identity and detect a new occupant on either side."""
    from crs_tools.metadata import native_streams

    (suffix,route),=native_streams.routes('Command').items()
    def commands(records):
        owners=native_asset_owners.asset_owners({oid:row for oid,row in records.items()
            if any(path.endswith('/Ext/CommandModule.bsl') and '/Commands/' in path for path in row['files'])})
        by_key,by_path={},{}
        for oid,row in owners.items():
            owner=row['object_id']
            if row['kind']!='Command' or owner not in before or owner not in after:continue
            path=native_streams.export_path(row,route)
            if path not in records[owner]['files']:continue
            if (owner,path) in by_path:
                raise ValueError('Competing command modules at the same path: '+path)
            by_key[owner,oid+suffix]=path
            by_path[owner,path]=oid+suffix
        return by_key,by_path

    source,previous=commands(before)
    target,current=commands(after)
    result=CommandModulePaths()
    for pair in source.keys() & target.keys():
        if source[pair]!=target[pair]:
            result.moves[pair[1]]=source[pair],target[pair]
    for slot in previous.keys() & current.keys():
        if previous[slot]!=current[slot]:
            result.reused[slot[1]]=previous[slot],current[slot]
    return result


def positions(objects):
    """Positions are per class within the owner's declared child collection."""
    lookup={(row['parent_id'],row['kind'],row['name']):oid for oid,row in objects.items()}
    result={}
    for parent,row in objects.items():
        children=row['node'].find(Q+'ChildObjects');counts={}
        for child in ([] if children is None else children):
            kind=child.tag.removeprefix(Q);oid=lookup.get((parent,kind,child.text))
            if oid is None:continue
            result[oid]=counts.get(kind,0);counts[kind]=result[oid]+1
    return result


def changed_child_memberships(source,target):
    """Find existing owners whose registered child UUIDs changed."""
    def memberships(records):
        groups={}
        for oid,row in records.items():
            parent=row.get('parent_id')
            if parent in records:groups.setdefault(parent,set()).add(oid)
        return groups

    before=memberships(source);after=memberships(target)
    return {oid for oid in (before.keys()|after.keys())&source.keys()&target.keys() if before.get(oid)!=after.get(oid)}


def collection_removal_projection(plan, source, target, source_files, target_files):
    """Find source registrations that can be removed before compiling other edits."""
    from crs_tools.formats import xml_namespaces

    removed=set(plan['removed_ids'])
    if not removed or plan.get('vendor_support_delta'):
        return None
    owners={}
    old_files=set()
    for oid in removed:
        record=source[oid]
        old_files.update(record['files'])
        parent=record['parent_id']
        if parent in target:
            owners.setdefault(parent,set()).add((record['kind'],record['name']))
    changed={name for op in plan['operations'] for name in op.get('changed_files', ())}
    created_files={name for oid in plan['new_ids'] for name in target[oid]['files']}
    reused=old_files & target_files.keys()
    if not owners or reused-created_files or any(op.get('relocated') for op in plan['operations']):
        return None
    remaining=changed-(old_files-reused)
    for oid,members in owners.items():
        path=target[oid]['path']
        if source[oid]['path']!=path:
            return None
        text=source_files[path].decode('utf-8-sig')
        root,scopes=xml_namespaces.parse(text)
        children=root[0].find(Q+'ChildObjects')
        if children is None:
            return None
        omitted=[child for child in children if (child.tag.removeprefix(Q),child.text) in members]
        if len(omitted)!=len(members):
            return None
        for child in omitted:
            children.remove(child)
        projected=xml_namespaces.render(root,text,scopes).encode('utf-8')
        if xml_compare.file_equal(path,projected,target_files[path]):
            remaining.discard(path)
    return owners, remaining


def plan(request, *, objects=None, inputs=None):
    (source,old_files,old,old_root),(target,new_files,new,new_root)=complete_inputs(request) if inputs is None else inputs
    from crs_tools.changes import complete_resource_removals
    baseline_fingerprint=fingerprint(old_files)
    target_fingerprint=fingerprint(new_files)
    if objects is None:objects=metadata_context.context_objects(request['context'])
    explicit_removals,resource_control=complete_resource_removals.plan(old_files,new_files,old,new,objects)
    new_files,new=without_obsolete_files(new_files,new,resource_control)
    obsolete=complete_obsolete_template_files(old_files,old,new_files,new)
    new_files,new=without_obsolete_files(new_files,new,obsolete)
    from crs_tools.exports.partial_vendor_support import LIST_PATH,embedded_bindings,native_delta
    source_support=embedded_bindings(old_files,old)
    if source_support:
        oid=old_root['id']
        for key in source_support.values():
            owners=[owner for owner,docs in objects.items() for item in docs[0][11][1::2] if s.val(item)==key]
            if owners!=[oid]:raise ValueError('Invalid vendor support ownership or version: '+key)
    target_support=embedded_bindings(new_files,new)
    if target_support and not source_support and LIST_PATH in old_files:
        raise ValueError('Cannot establish source vendor support list: '+LIST_PATH)
    support_delta=native_delta(source_support,target_support,lambda old,new:old_files[old]==new_files[new])
    if support_delta['added']:
        existing={s.val(item) for docs in objects.values() for item in docs[0][11][1::2]}
        collision=support_delta['added'].keys() & existing
        if collision:raise ValueError('New vendor support record already exists: '+min(collision))
    support_paths={name for operation in ('added','changed','removed') for name in support_delta[operation].values()}
    for rename in support_delta.get('renamed',{}).values():
        support_paths.update(rename.values())
    source_cf=request.get('compiler',{}).get('base_cf')
    if 'ConfigDumpInfo.xml' in old_files:
        baseline_versions(old_files['ConfigDumpInfo.xml'],objects,source_support,root=old_root)
    else:
        from crs_tools.cache.baseline_state import verify_frozen_versions
        source_cf=verify_frozen_versions(request,source,baseline_fingerprint,old_root['id'],objects)
    if set(old)!=set(objects):raise ValueError('Source export must contain every stored repository object')
    for oid,record in old.items():
        m=objects[oid][0];kind=runtime_kind(record,old)
        cls=structure.bound_class_id(record,old,s.val(m[2]))
        if cls!=s.val(m[2]) or record['parent_id']!=s.val(m[3]) or record['name']!=s.val(m[9]):raise ValueError('Source export identity differs from repository')
        prefix=str(Path(record['path']).with_suffix('')).replace('\\','/')+'/'
        companions={name[len(prefix):] if name.startswith(prefix) else name for name in record['files'] if name!=record['path']}
        if record['kind'] in ('Form','CommonForm') and 'Ext/Form.xml' not in companions:raise ValueError('Source export is missing Form.xml')
        if kind=='CommonModule' and s.val(m[11][0])!='0' and 'Ext/Module.bsl' not in companions:raise ValueError('Source export is missing Module.bsl')
        if {'Ext/'+rule['file'] for rule in profiles.content_files(kind).values() if rule.get('required')}-companions:raise ValueError('Source export is missing required companion files')
        if record['kind'] in ('Template','CommonTemplate') and s.val(m[11][0])!='0' and not companions.intersection(('Ext/Template.xml','Ext/Template.bin','Ext/Template.txt')):
            raise ValueError('Source export is missing template contents')
    if old_root['id']!=new_root['id']:raise ValueError('Target export belongs to another configuration')
    search_aliases=confirmed_search_aliases(old_files,new_files,old,new,objects,source_cf,
        request.get('platform'),old_root['id'])
    operations=[];renamed_paths={};ordinals=positions(new);prior_ordinals=positions(old);changed_parents=changed_child_memberships(old,new)
    order_changes={oid for oid in prior_ordinals.keys()&ordinals.keys() if prior_ordinals[oid]!=ordinals[oid]}
    reordered_parents={new[oid]['parent_id'] for oid in order_changes}
    collection_changes=changed_parents|reordered_parents
    def position_groups(records,ordered):
        groups={}
        for member in ordered:
            record=records[member]
            groups.setdefault((record['parent_id'],record['kind']),[]).append(member)
        return groups
    original_groups=position_groups(old,prior_ordinals)
    target_groups=position_groups(new,ordinals)
    changed_groups={group for group in original_groups.keys()|target_groups.keys()
                    if original_groups.get(group,[])!=target_groups.get(group,[])}
    source_groups={}
    for group in changed_groups & original_groups.keys():
        members=original_groups[group]
        parent=group[0]
        if parent not in source_groups:source_groups[parent]=metadata_context.child_groups(objects[parent][0])
        descriptor=source_groups[parent].get(s.val(objects[members[0]][0][2]))
        metadata_context.verify_collection_positions(members,target_groups.get(group,()),objects,
            descriptor=descriptor,root=old_root['id'])
    explicit_owners={row['owner_id'] for row in explicit_removals.values()}
    for oid,record in new.items():
        prior=old.get(oid);changed=[]
        if prior and (prior['kind']!=record['kind'] or prior['parent_id']!=record['parent_id']):raise ValueError('Export class or owner cannot change for an existing UUID')
        previous=relocated_files(prior,record)
        current=set(record['files'])
        for name in sorted(current|previous.keys()):
            # A different UUID may occupy the same path on either side.
            if name not in previous or name not in current or (
                    name not in search_aliases and not file_equal(name,old_files,new_files,before_name=previous[name])):
                changed.append(name)
        if record is new_root:
            changed=sorted(set(changed)|support_paths)
        position=ordinals.get(oid)
        position_changed=False
        if prior is not None and position is not None:
            header=objects[oid][0]
            source_position=int(s.val(header[10]))
            group=(prior['parent_id'],prior['kind'])
            bound=s.val(header[4])==old_root['id']
            if prior_ordinals.get(oid)==position and (bound or group in changed_groups):
                position=source_position
            position_changed=source_position!=position
        relocated=prior is not None and prior['path']!=record['path']
        if prior and not changed and not position_changed and not relocated and oid not in collection_changes|explicit_owners:continue
        operation=dict(operation='Изменение' if prior else 'Создание',object_id=oid,kind=runtime_kind(record,new),
                       xml_path=str(target/record['path']),changed_files=changed,position=position,position_changed=position_changed)
        if relocated:
            operation['relocated']=True
            renamed_paths.update((old_path,path) for path,old_path in previous.items() if old_path!=path)
        if oid in changed_parents:operation['child_membership_changed']=True
        operations.append(operation)
    removed=[oid for oid in old if oid not in new]
    for oid in removed:
        record=old[oid]
        operations.append(dict(operation='Удаление',object_id=oid,kind=runtime_kind(record,old),parent_id=record['parent_id']))
    operation_ids={op['object_id'] for op in operations}
    result=dict(operations=operations,removed_ids=removed,new_ids=[oid for oid in new if oid not in old],
                capture_ids=sorted(op['object_id'] for op in operations if op['operation']!='Создание'),
                xml_paths=[op['xml_path'] for op in operations if op['operation']=='Изменение'],target_fingerprint=target_fingerprint,
                baseline_fingerprint=baseline_fingerprint,object_count=len(new),unchanged_count=sum(oid in old and oid not in operation_ids for oid in new))
    if order_changes:result['collection_position_ids']=sorted(order_changes)
    existing=operation_ids & old.keys() & new.keys()
    modules=command_module_paths({oid:old[oid] for oid in existing},{oid:new[oid] for oid in existing})
    renamed_paths.update(modules.moves.values())
    created=result['new_ids']
    replacements=replaced_object_paths(removed,created,
        ((oid,name) for oid in removed for name in old[oid]['files']),
        ((oid,name) for oid in created for name in new[oid]['files']))
    replacements.update(modules.replacements())
    if replacements:result['replaced_paths']=sorted(replacements)
    if renamed_paths:result['renamed_paths']=renamed_paths
    if support_paths:result['vendor_support_delta']=support_delta
    if obsolete:result['obsolete_template_files']=obsolete
    if resource_control:result['obsolete_resource_files']=resource_control
    if explicit_removals:
        result['explicit_resource_removals']=explicit_removals
        for field, root_only in (('root_resource_removals',True),('module_removals',False)):
            paths={row['path']:row['version'] for row in explicit_removals.values()
                   if (row['owner_id']==old_root['id'])==root_only}
            if paths:result[field]=paths
    if search_aliases:result['equivalent_calculation_search']=sorted(search_aliases)
    return result
