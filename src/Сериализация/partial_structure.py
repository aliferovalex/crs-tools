"""Discover stored-object lifecycle changes from complete materialized owners.

Sparse absence is never deletion. Every new declaration must be registered at
its schema-derived path; removals originate in an edited parent's child list.
This is a local compiler plan, not repository metadata or write authorization.
"""
import copy
from pathlib import PurePosixPath

import configuration_export as export
import metadata_structure
import native_streams
import partial_baseline as partial
import partial_form_files
import partial_resource_files
import partial_vendor_support
import repository_cache
import root_registration_edits
import standalone_exchange
import xml_compare
import xml_namespaces


def compilation_bodies(data,frozen,structure):
    """One source of body selection for compilation and packet verification."""
    plan=structure['plan'];selected=set(plan['object_ids'])
    if plan.get('root_registrations') or plan.get('opaque_root_streams'):selected.discard(data['root_id'])
    if not plan.get('resource_lifecycle'):return selected
    import partial_compilation
    required=selected&(set(plan['new_ids'])|set(plan.get('relocated_objects',{}))|set(plan['owner_ids']))
    return required|partial_compilation.bootstrap_bodies(data,frozen,selected-required,structure['files'])


def compilation_inputs(data,frozen,structure):
    """Provide the same temporary inputs during compilation and binding."""
    plan=structure['plan'];files=structure['files']
    lifecycle=plan.get('resource_lifecycle')
    if lifecycle:files=partial_resource_files.bootstrap_files(data,frozen,files,lifecycle)
    control=partial_resource_files.root_control_paths(plan)
    exchange=plan.get('standalone_exchange')
    if exchange and exchange.get('retained'):control.add(standalone_exchange.PATH)
    inputs={name:raw for name,raw in files.items() if name not in control}
    if exchange and not exchange.get('retained'):
        name=standalone_exchange.PATH
        inputs[name]=standalone_exchange.project(inputs[name],exchange)
    return inputs


def carried_positions(plan):
    positions=root_registration_edits.carried_positions(plan['root_registrations'],plan['carried_root_members']) if plan.get('carried_root_members') else {}
    for collections in plan.get('carried_collections',{}).values():
        for row in collections.values():
            before={child:pos for pos,child in enumerate(row['before'])}
            after={child:pos for pos,child in enumerate(row['after'])}
            positions.update((child,(before[child],after[child])) for child in row['omitted'])
    return positions


def carried_position_ids(plan):
    return {child for child,(old,new) in carried_positions(plan).items() if old!=new}


def stored_path(owner_kind,owner_path,kind,name):
    if not name or name in ('.','..') or any(c in name for c in '/\\:'):
        raise ValueError('Invalid partial stored child name')
    prefix='' if owner_kind=='Configuration' else str(PurePosixPath(owner_path).with_suffix(''))+'/'
    return partial.relative(prefix+export.folder(kind)+'/'+name+'.xml')


def child_paths(node,path):
    profile=metadata_structure.profile(node.tag.removeprefix(export.Q))
    rules={row['xml_name']:row for row in profile['collections']}
    children=node.find(export.Q+'ChildObjects');found={}
    for child in (() if children is None else children):
        kind=child.tag.removeprefix(export.Q);rule=rules.get(kind)
        if child.tag!=export.Q+kind or rule is None:raise ValueError('Unknown partial child collection')
        if rule['storage']!='stored_name':continue
        name=child.text or '';pair=(kind,name)
        if child.attrib or len(child) or pair in found:
            raise ValueError('Invalid or duplicate partial stored child')
        target=stored_path(profile['xml_name'],path,kind,name)
        found[pair]=(target,rule)
    return found


def discover(data,frozen,working,snapshot,*,include_content=False,resource_files=None,replaced_files=(),excluded_files=(),renamed_files=None,additional_owners=(),root_edit=None,root_retargets=None,source=None,platform=None):
    """Diff stored UUIDs through schema registrations, including renamed paths.

    The parent UUID and class are invariant. An unchanged obsolete source copy
    may remain in a sparse workspace; only the registered whole target is used.
    Addressed callers may include ordinary submitted owners in this same plan;
    CF-backed callers keep the structural-only discovery contract by default.
    """
    support=partial_vendor_support.submitted_change(data,working,snapshot,frozen=frozen)
    if support is None:
        snapshot={name:row for name,row in snapshot.items() if name not in data.get('vendor_support',{})}
    support_delta=support['delta'] if support else None
    support_lifecycle=bool(support_delta and (support_delta['added'] or support_delta['removed'] or support_delta.get('renamed')))
    if support_lifecycle and include_content:
        raise ValueError('Vendor support inventory changes require a full or partial configuration baseline')
    compound=None;resources=None;root_added={};root_removed={};root_resource_plan=None;standalone=False;additional=set(additional_owners)
    if not include_content:
        root_resource_plan,root_removed=partial_resource_files.root_resource_removals(data,snapshot,working)
        removed_outputs={name for key in root_removed for name in data['entries'][key]['outputs']}
        if root_resource_plan is not None:
            snapshot={name:row for name,row in snapshot.items()
                      if name!=partial_resource_files.ROOT_RESOURCE_PLAN and name not in removed_outputs}
        root_added=partial_resource_files.new_root_resource_routes(data,snapshot,source,platform)
        standalone=partial_resource_files.needs_standalone_plan(data,frozen,working,snapshot)
        resources=partial_resource_files.lifecycle(data,frozen,working,snapshot,root_additions=root_added,root_removals=root_removed)
        compound=partial_resource_files.resolve(data,frozen,snapshot,allow_unknown=True,
            **(dict(target_routes=resources['resources']['routes'],renamed_paths=resources['renamed_paths']) if resources else {}))
        resource_files=dict(resource_files or {})
        resource_files.update({name:dict(owner_id=data['entries'][key]['owner_id']) for name,key in compound['bindings'].items()})
        replaced_files=set(replaced_files)|compound['omitted'].keys()
        if resources:
            resource_files.update(resources['files']);replaced_files.update(resources['replaced'])
            excluded_files=set(excluded_files)|resources['retired_files']
            renamed_files=dict(renamed_files or {},**resources.get('renamed_paths',{}))
    definitions={row['definition']['path']:oid for oid,row in data['objects'].items() if row['definition']}
    original={};target={};by_path={}
    def read(path,source=False):
        base=frozen if source else working;rows=data['files'] if source else snapshot
        from partial_compilation import frozen_file
        raw=frozen_file(base,path,rows[path]).read_bytes()
        if repository_cache.digest(raw)!=rows[path]['sha256']:raise ValueError('Partial structure source changed: '+path)
        xml_compare.document(raw.decode('utf-8-sig'));root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        if root.tag!=export.Q+'MetaDataObject':return None
        if len(root)!=1:raise ValueError('Invalid partial metadata wrapper')
        node=root[0];oid=node.get('uuid')
        from compiled_graph import identifier
        if not oid or identifier(oid)!=oid:raise ValueError('Invalid partial metadata identity')
        metadata_structure.profile(node.tag.removeprefix(export.Q))
        name=node.findtext(export.Q+'Properties/'+export.Q+'Name')
        if not name or name in ('.','..') or any(c in name for c in '/\\:'):raise ValueError('Invalid partial metadata name')
        return dict(id=oid,kind=node.tag.removeprefix(export.Q),name=name,path=path,node=node,raw=raw)
    def prior(oid):
        if oid not in original:
            definition=data['objects'][oid]['definition']
            if definition is None:raise ValueError('Required partial source declaration is unavailable: '+oid)
            original[oid]=read(definition['path'],True)
            if original[oid]['id']!=oid:raise ValueError('Frozen partial metadata UUID changed')
        return original[oid]
    def remember(row):
        oid=row['id']
        if oid in target:raise ValueError('Duplicate partial metadata UUID')
        if oid in data['objects'] and row['kind']!=prior(oid)['kind']:raise ValueError('Partial metadata cannot change class')
        target[oid]=row;by_path[row['path']]=row
    deferred=[]
    for name,row in snapshot.items():
        if not name.endswith('.xml') or name=='ConfigDumpInfo.xml':continue
        if name in data['files'] and (name not in definitions or not include_content and row['sha256']==data['files'][name]['sha256'] and definitions[name] not in additional):continue
        item=read(name)
        if item is not None:
            if include_content and name in definitions and item['id']==definitions[name] and xml_compare.file_equal(name,prior(item['id'])['raw'],item['raw']):
                deferred.append(item)
            else:remember(item)
    # A clean source copy may remain next to its relocated target. Include an
    # unchanged submitted owner only when no target for its UUID supersedes it.
    for item in deferred:
        if item['id'] not in target:remember(item)
    if not target and resources is None and not support_lifecycle and not (root_edit or standalone):
        if additional:raise ValueError('Dependent resource owner requires a whole surviving declaration')
        return None
    root=next(oid for oid,row in data['objects'].items() if row['parent_id']=='00000000-0000-0000-0000-000000000000')
    if 'Configuration.xml' in by_path and by_path['Configuration.xml']['id']!=root:raise ValueError('Cannot replace the partial configuration root')
    if root in target and target[root]['path']!='Configuration.xml':raise ValueError('Cannot relocate the partial configuration root')
    new_ids=set(target)-data['objects'].keys();parents=set();removed=set();new_rows={};relocated={};claims={};walked=set()
    opaque_removals=set();native_members={};carried_collections={};opaque_relocation_roots=set()
    children_by_parent={}
    for child,entry in data['objects'].items():
        children_by_parent.setdefault(entry['parent_id'],{})[child]=entry['class_id']
    def materialized(oid):
        if oid in target:return target[oid]
        old=prior(oid);name=old['path']
        if name not in snapshot:raise ValueError('Materialize the whole partial parent for rename/registration: '+name)
        row=read(name)
        if row is None or row['id']!=oid:raise ValueError('Missing partial target parent declaration')
        remember(row);return row
    if support_lifecycle:
        _,list_key=partial_vendor_support.root_identity(materialized(root)['node'])
        if support['bindings'][partial_vendor_support.LIST_PATH]!=list_key:
            raise ValueError('Vendor support list changed native owner')
        resource_files=dict(resource_files or {})
        resource_files.update({name:dict(owner_id=root) for name in support['bindings']})
        renamed_files=dict(renamed_files or {})
        renamed_files.update({row['before']:row['after'] for row in support_delta.get('renamed',{}).values()})
    def relocate(row):
        oid=row['id'];old=prior(oid)
        if (row['path'],row['name'])!=(old['path'],old['name']):
            relocated[oid]=dict(before={key:old[key] for key in ('path','kind','name')},after={key:row[key] for key in ('path','kind','name')})
    def register(parent,pair,path,rule):
        row=by_path.get(path)
        if row is None:
            oid=definitions.get(path)
            if oid is not None and path in snapshot:row=materialized(oid)
        if row is None or row['kind']!=rule['item_type'] or row['name']!=pair[1]:
            raise ValueError('Missing or inconsistent new partial declaration: '+path)
        oid=row['id'];claim=(parent,path)
        if oid in claims:
            if claims[oid]!=claim:raise ValueError('Partial object has multiple parents or registrations')
            return oid
        claims[oid]=claim;row['parent_id']=parent
        if oid in data['objects']:
            if data['objects'][oid]['parent_id']!=parent:raise ValueError('Existing partial UUID cannot be recreated or moved to another parent: '+oid)
            relocate(row)
        else:
            new_rows[oid]=dict(parent_id=parent,class_id=rule.get('item_class_id'),local_version=None,
                definition={key:row[key] for key in ('path','kind','name')})
        walk(row)
        return oid
    def unavailable_child(owner,pair,path,rule,registered):
        if source is None or not rule.get('item_class_id'):
            raise ValueError('Removed partial child has no verified source declaration: '+path)
        import ibcmd_backend,native_collections
        oid=owner['id'];cls=rule['item_class_id']
        key=(oid,cls)
        if key not in native_members:
            body=ibcmd_backend.read_records(source,{oid})[oid]
            _,collections,_=native_collections.groups(body,oid,owner['kind'],platform,(cls,))
            members=collections.get(cls,[])
            registered_paths={p:source_path for p,(source_path,_) in registered.items() if p[0]==pair[0]}
            recorded={child:row['definition'] for child,row in data['objects'].items()
                      if (row['parent_id'],row['class_id'])==(oid,cls)}
            if (len(members)!=len(registered_paths) or len(members)!=len(recorded) or set(members)!=recorded.keys()
                    or any(recorded[child] is not None and recorded[child]['path']!=source_path
                           for source_path,child in zip(registered_paths.values(),members))):
                raise ValueError('Native child collection differs from whole source owner: '+path)
            native_members[key]=dict(zip(registered_paths,members))
        child=native_members[key][pair]
        row=data['objects'].get(child)
        if row is None or row['definition'] is not None or (row['parent_id'],row['class_id'])!=(oid,cls):
            raise ValueError('Native child ownership differs from whole source owner: '+path)
        return child

    def walk(row):
        oid=row['id']
        if oid in walked:return
        walked.add(oid)
        old={} if oid in new_ids else child_paths(prior(oid)['node'],prior(oid)['path'])
        current=child_paths(row['node'],row['path'])
        def ordered(rows):
            groups={}
            for kind,name in rows:groups.setdefault(kind,[]).append(name)
            return groups
        before,after=ordered(old),ordered(current)
        changed={kind for kind in before.keys()|after.keys() if before.get(kind)!=after.get(kind)}
        old_ids={pair:definitions.get(path) for pair,(path,_) in old.items()}
        changed.update(pair[0] for pair,(path,_) in current.items()
                       if pair in old and path in by_path and by_path[path]['id']!=old_ids[pair])
        if oid not in new_ids and changed:parents.add(oid)
        moved_registrations={pair for pair,(path,_) in current.items()
                             if pair in old and old[pair][0]!=path and old_ids[pair] is None}
        opaque={}
        for pair,(path,rule) in old.items():
            if (pair[0] in changed or pair in moved_registrations) and old_ids[pair] is None:
                opaque[pair]=old_ids[pair]=unavailable_child(row,pair,path,rule,old)
        kept={};displaced={}
        for pair,(path,rule) in current.items():
            old_path=old.get(pair,(None,None))[0];old_id=old_ids.get(pair)
            supplied=by_path.get(path)
            if pair in moved_registrations and supplied is None:
                kept[pair]=old_id
                opaque_relocation_roots.add(old_id)
                continue
            if old_path!=path or pair not in old or supplied is not None and supplied['id']!=old_id:
                child=register(oid,pair,path,rule);kept[pair]=child
                if old_id is not None and old_id!=child:displaced[pair]=old_id
            elif old_id is not None:kept[pair]=old_id
        for pair,(path,rule) in old.items():
            if pair in current:continue
            child=old_ids[pair]
            if child is None or data['objects'][child]['parent_id']!=oid:
                raise ValueError('Removed partial child has no verified source declaration: '+path)
            displaced[pair]=child
        retained=set(kept.values())
        removed.update(set(displaced.values())-retained)
        if not opaque:return
        import compiled_graph,ibcmd_backend,native_metadata as native,opaque_root_removals
        bodies=ibcmd_backend.read_records(source,set(opaque.values()))
        for pair,child in opaque.items():
            if child not in retained:
                proof=opaque_root_removals.prove(data,bodies,{child},platform)
                if proof[child]['name']!=pair[1]:raise ValueError('Native child name differs from whole source owner: '+old[pair][0])
                opaque_removals.add(child);continue
            compiled_graph.common_identity(native.Parser(bodies[child].decode('utf-8-sig')).documents(),child,pair[1])
            kind=pair[0];cls=old[pair][1]['item_class_id']
            groups=carried_collections.setdefault(oid,{})
            if cls not in groups:
                groups[cls]=dict(kind=kind,before=[old_ids[kind,name] for name in before[kind]],
                                 after=[kept[kind,name] for name in after[kind]],omitted={})
            groups[cls]['omitted'][child]=pair[1]
    root_renames={}
    def claim_root_rename(row):
        oid=row['id'];old=prior(oid);cls=data['objects'][oid]['class_id']
        prefix=export.folder(row['kind'])+'/'
        if (source is None or root_registration_edits.classes().get(row['kind'])!=cls
                or old['path']!=prefix+old['name']+'.xml' or row['path']!=prefix+row['name']+'.xml'
                or row['name']==old['name']):
            raise ValueError('Top-level rename requires a verified UUID and canonical name/path')
        claims[oid]=(root,row['path'])
        relocate(row);root_renames[oid]=relocated[oid]
        walk(row)

    explicit_removals=set()
    if root_edit:
        if include_content or root in target:raise ValueError('Root collection plan requires an unavailable Configuration.xml')
        registrations=root_edit[1];classes=root_registration_edits.classes()
        for kind,entry in registrations.items():
            rule=dict(item_type=kind,item_class_id=classes[kind])
            explicit_removals.update(set(entry['before'])-set(entry['after']))
            for oid in entry['after']:
                if oid in data['objects']:
                    source_row=data['objects'][oid]
                    if (source_row['parent_id'],source_row['class_id'])!=(root,classes[kind]):
                        raise ValueError('Existing root registration cannot change class or owner: '+oid)
                    if source_row['definition'] is None:continue
                    before=prior(oid)
                    row=target.get(oid,before)
                    if (row['path'],row['name'])!=(before['path'],before['name']):
                        claim_root_rename(row)
                    continue
                row=target.get(oid)
                if row is None:raise ValueError('Missing XML for new root registration: '+oid)
                path=export.folder(kind)+'/'+row['name']+'.xml'
                if row['path']!=path:raise ValueError('New root registration is outside its canonical XML path: '+row['path'])
                register(root,(kind,row['name']),path,rule)
        removed.update(explicit_removals)
        parents.add(root)
    # Claim each rename through the whole parent declaration or the native root
    # inventory. Replacing a UUID under the same name still needs its parent.
    for oid,row in list(target.items()):
        if oid in data['objects']:
            parent=data['objects'][oid]['parent_id']
            if oid==root:relocate(row);walk(row)
            elif row['path']!=prior(oid)['path'] or row['name']!=prior(oid)['name']:
                if parent==root and data['objects'][root]['definition'] is None:
                    if oid not in root_renames:claim_root_rename(row)
                else:materialized(parent)
            else:walk(row)
        elif row['path'] in definitions and oid not in claims:materialized(data['objects'][definitions[row['path']]]['parent_id'])
    for oid,row in list(target.items()):
        if oid in data['objects'] and (oid==root or row['path']==prior(oid)['path'] and row['name']==prior(oid)['name']):walk(row)
    # A claim in a renamed sibling registration is survival, not deletion.
    removed.difference_update(claims)
    for oid,row in target.items():
        if oid in data['objects'] and oid!=root and (row['path'],row['name'])!=(prior(oid)['path'],prior(oid)['name']) and oid not in claims:
            raise ValueError('Partial stored-object rename needs a matching whole parent registration')
    if (not parents and not new_ids and not relocated and not include_content and resources is None
            and not (support_lifecycle or standalone) and not additional_owners):return None
    if set(new_rows)!=new_ids:raise ValueError('Orphan new partial metadata declaration')
    pending=list(removed)
    while pending:
        parent=pending.pop()
        for oid,row in data['objects'].items():
            if row['parent_id']==parent and oid not in removed:removed.add(oid);pending.append(oid)
    for oid in removed:
        if data['objects'][oid]['definition'] is None and oid not in opaque_removals:
            if source is None:raise ValueError('Opaque removal requires the original CF: '+oid)
            opaque_removals.add(oid)
    if parents&removed or set(relocated)&removed:raise ValueError('Deleted partial owner has competing child edits')
    if any(row['parent_id'] in removed for row in new_rows.values()):raise ValueError('New partial object has a deleted parent')
    if root_renames:
        if root_renames.keys()&(removed|explicit_removals):raise ValueError('Deleted root member cannot be renamed')
        root_renames=root_registration_edits.prove_renames(data,source,platform,root_renames,root_edit[1] if root_edit else {},new_rows)
    opaque_relocations={}
    if opaque_relocation_roots:
        import compiled_graph,ibcmd_backend,metadata_identifiers,native_metadata as native,native_object_reader
        branch=set();pending=list(opaque_relocation_roots)
        while pending:
            oid=pending.pop()
            entry=data['objects'][oid]
            if oid in branch or oid in removed or entry['definition'] is not None or any(
                    data['entries'][key]['outputs'] for key in entry['entries']):
                raise ValueError('Renamed owner requires a completely unrepresented child branch: '+oid)
            branch.add(oid);pending.extend(children_by_parent.get(oid,{}))
        for oid,raw in ibcmd_backend.read_records(source,branch).items():
            body=native.Parser(raw.decode('utf-8-sig')).documents()
            identity=compiled_graph.common_identity(body,oid)
            entry=data['objects'][oid];children=children_by_parent.get(oid,{})
            kind=metadata_identifiers.class_labels().get(entry['class_id'])
            if kind is None:raise ValueError('Unrecognized renamed child native class: '+oid)
            groups=native_object_reader.stored_collections(body,native_streams.family(kind),children.values())
            if {child:cls for cls,members in groups.items() for child in members}!=children:
                raise ValueError('Renamed child native collection differs from coverage: '+oid)
            opaque_relocations[oid]=dict(name=native.val(identity[2]),parent_id=entry['parent_id'],
                                         children=children,body_sha256=repository_cache.digest(raw))
    renamed_paths={}
    for name,row in data['files'].items():
        destinations=set()
        for oid in row['owner_ids']:
            if oid not in relocated:continue
            old=relocated[oid]['before']['path'];new=relocated[oid]['after']['path']
            if name==old:destinations.add(new)
            elif name.startswith(old[:-4]+'/'):destinations.add(new[:-4]+name[len(old)-4:])
            elif old==new:destinations.add(name)
            else:raise ValueError('Relocated partial file has no verified owner prefix: '+name)
        if len(destinations)>1:raise ValueError('Shared partial file has conflicting relocation paths')
        if destinations and next(iter(destinations))!=name:renamed_paths[name]=next(iter(destinations))
    for name,path in (renamed_files or {}).items():
        if name not in data['files']:raise ValueError('Relocated resource has no frozen source: '+name)
        renamed_paths[name]=partial.relative(path)
    virtual=copy.deepcopy(data)
    virtual['objects']={oid:row for oid,row in virtual['objects'].items() if oid not in removed};virtual['objects'].update(new_rows)
    for oid,row in relocated.items():virtual['objects'][oid]['definition']=copy.deepcopy(row['after'])
    for entry in virtual['entries'].values():entry['outputs']=[renamed_paths.get(name,name) for name in entry['outputs']]
    for oid,row in new_rows.items():virtual['entries'][oid]=dict(owner_id=oid,status='supported',outputs=[row['definition']['path']],version=None)
    sources={}
    for name,row in data['files'].items():
        if removed&set(row['owner_ids']):continue
        path=renamed_paths.get(name,name)
        if path in sources:raise ValueError('Partial target file has multiple source paths')
        sources[path]=(name,row)
    prefixes=sorted(((row['definition']['path'][:-4]+'/',oid) for oid,row in new_rows.items()),reverse=True,key=lambda value:len(value[0]))
    def created_owner(name):
        if name in by_path and by_path[name]['id'] in new_ids:return by_path[name]['id']
        if resource_files and name in resource_files and resource_files[name].get('target_streams'):return resource_files[name]['owner_id']
        return next((oid for prefix,oid in prefixes if name.startswith(prefix)),None)
    retired={name for name in set(renamed_paths)-sources.keys() if created_owner(name) is None}
    for name,row in snapshot.items():
        old_file=data['files'].get(name)
        if old_file and (name in retired or removed&set(old_file['owner_ids'])) and created_owner(name) is None and row['sha256']!=old_file['sha256']:
            from partial_compilation import frozen_file
            before=frozen_file(frozen,name,old_file).read_bytes();after=(working/name).read_bytes()
            if repository_cache.digest(after)!=row['sha256'] or not xml_compare.file_equal(name,before,after):
                raise ValueError('Deleted or relocated partial object has competing local edits: '+name)
    selected=set(parents)|new_ids|set(relocated)
    if standalone:selected.add(root)
    if root_retargets:selected.add(root)
    if support_lifecycle:selected.add(root)
    if not additional<=target.keys()-new_ids-removed:raise ValueError('Dependent resource owner requires a whole surviving declaration')
    selected.update(additional)
    if resources:selected.update(row['owner_id'] for rows in resources['plan'].values() for row in rows.values())
    if compound:
        selected.update(data['entries'][key]['owner_id'] for key in set(compound['bindings'].values())|set(compound['omitted'].values()))
    if include_content:selected.update(set(target)-removed)
    optional_modules=partial_form_files.modules(virtual)
    selected.update(optional_modules[name][0] for name in snapshot if name in optional_modules and name not in sources)
    for name,row in snapshot.items():
        if name in sources and name!='ConfigDumpInfo.xml':
            old,old_file=sources[name]
            if name!=old or row['sha256']!=old_file['sha256']:selected.update(old_file['owner_ids'])
    if not selected<=virtual['objects'].keys():raise ValueError('Partial structure changes have an unverified owner')
    expected={};file_owners={}
    opaque_root=compound is not None and root in selected and data['objects'][root]['definition'] is None
    root_streams,root_files=partial_resource_files.opaque_root_scope(data,frozen,working,snapshot,compound,
        retargeted=root_retargets or ()) if opaque_root else ([],set())
    if opaque_root:root_streams=sorted(set(root_streams)|root_added.keys()|root_removed.keys())
    if root_added:
        root_files.update(name for name,row in resources['files'].items() if set(row['streams'])&root_added.keys())
    if opaque_root and not (root_edit or root_streams):selected.remove(root)
    for name in snapshot:
        if name in retired or name in excluded_files:continue
        if name in sources:owners=set(sources[name][1]['owner_ids'])
        elif name in by_path:owners={by_path[name]['id']}
        elif name in optional_modules:owners={optional_modules[name][0]}
        elif resource_files and name in resource_files:
            owners={resource_files[name]['owner_id']}
            if not owners<=virtual['objects'].keys():raise ValueError('New resource has a deleted owner: '+name)
        else:
            candidates=[oid for prefix,oid in prefixes if name.startswith(prefix)];owners=set(candidates[:1])
            if not owners:
                old=data['files'].get(name)
                if old and removed&set(old['owner_ids']):continue
                raise ValueError('New partial files require explicit creation support: '+name)
        if not owners&selected:continue
        if opaque_root and root in owners and name not in root_files:continue
        if len(owners)!=1:raise ValueError('Shared partial structure file ownership: '+name)
        raw=(working/name).read_bytes()
        if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Partial structure files changed while staging')
        expected[name]=raw;file_owners[name]=sorted(owners)
    for name,(_,row) in sources.items():
        if (selected&set(row['owner_ids']) and not (opaque_root and root in row['owner_ids'])
                and name not in snapshot and name not in replaced_files
                and name not in data.get('vendor_support',{})):
            raise ValueError('Materialize every selected owner file before compilation: '+name)
    if root_edit:
        expected[root_registration_edits.PLAN_FILE]=root_edit[0]
        file_owners[root_registration_edits.PLAN_FILE]=[root]
    if root_removed:
        expected[partial_resource_files.ROOT_RESOURCE_PLAN]=root_resource_plan
        file_owners[partial_resource_files.ROOT_RESOURCE_PLAN]=[root]
    proof=dict(schema=1,kind='partial-stored-lifecycle',object_ids=sorted(selected),owner_ids=sorted(parents),
        new_ids=sorted(new_ids),removed_ids=sorted(removed),new_objects=new_rows,
        removed_records=sorted(name for name,row in data['entries'].items() if row['owner_id'] in removed),
        submitted_files={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=file_owners[name]) for name,raw in sorted(expected.items())})
    if root_streams:proof['opaque_root_streams']=root_streams
    if not include_content:
        name=standalone_exchange.PATH
        if name in expected:
            import ibcmd_backend
            from partial_compilation import frozen_file
            additions=resources['plan']['new_streams'] if resources else {}
            routes={**partial_resource_files.root_resource_routes(data),**additions}
            key,=(key for key,route in routes.items() if route['path']==name and route['owner_id']==root)
            old=ibcmd_backend.read_records(source,{key})[key] if key in data['entries'] else None
            previous=frozen_file(frozen,name,data['files'][name]).read_bytes() if name in data['files'] else None
            removed_streams=resources['plan']['removed_streams'] if resources else {}
            available=(data['entries'].keys()|additions.keys())-removed_streams.keys()
            decoder=native_streams.decoder_context('Configuration',{key},available,required=False)
            proof['standalone_exchange']=standalone_exchange.plan(virtual,key,expected[name],old,previous,
                retain_without_export=not (decoder or removed),source_data=data)
    if root_removed:proof['root_resource_removals']=sorted(root_removed)
    if root_retargets:proof['opaque_root_retargets']=root_retargets
    if opaque_removals:proof['opaque_root_removal_ids']=sorted(opaque_removals)
    if carried_collections:proof['carried_collections']=carried_collections
    if opaque_relocations:proof['opaque_relocations']=opaque_relocations
    if root_renames:proof['root_renames']=root_renames
    if root_edit:
        proof['root_registrations']=root_edit[1]
        carried=root_registration_edits.carried_members(data,root_edit[1])
        if carried:
            proof['carried_root_members']=carried
            proof['opaque_root_position_ids']=sorted(oid for oid,(before,after) in root_registration_edits.carried_positions(root_edit[1],carried).items()
                                                   if before!=after)
    if support_lifecycle:
        proof['vendor_support_delta']=support_delta
        virtual['vendor_support']=support['bindings']
    replacement={} if support_lifecycle else partial_vendor_support.submitted_replacement(data,working,proof['submitted_files'])
    if replacement:
        if len(replacement)==1:proof['vendor_support_record']=next(iter(replacement))
        else:proof['vendor_support_records']=sorted(replacement)
    if compound and (compound['bindings'] or compound['omitted']):
        entries={key:copy.deepcopy(virtual['entries'][key]) for key in set(compound['bindings'].values())|set(compound['omitted'].values())}
        for name,key in compound['omitted'].items():entries[key]['outputs'].remove(name)
        for name,key in compound['bindings'].items():entries[key]['outputs'].append(name)
        proof.update(resource_entries=entries,removed_resource_files=sorted(compound['omitted']))
        virtual['entries'].update(copy.deepcopy(entries))
    if resources:
        for key in resources['plan'].get('source_streams',{}).keys()|resources['plan'].get('replacement_streams',{}).keys():
            virtual['entries'][key].update(status='supported',reason='',outputs=sorted(name for name,row in resources['files'].items()
                if key in row.get('target_streams',row['streams'])))
    for key,row in virtual['entries'].items():
        if key in data['entries'] and row['outputs']!=data['entries'][key]['outputs']:
            proof.setdefault('resource_entries',{})[key]=copy.deepcopy(row)
    if relocated:proof['relocated_objects']=relocated
    if relocated or renamed_paths:proof['renamed_paths']=renamed_paths
    if resources:
        proof['resource_lifecycle']=resources['plan']
        proof['removed_records']=sorted(set(proof['removed_records'])|resources['plan']['removed_streams'].keys())
        proof['removed_resource_files']=sorted(set(proof.get('removed_resource_files',()))|resources['replaced']-expected.keys())
        if 'resource_entries' in proof:
            proof['resource_entries']={key:row for key,row in proof['resource_entries'].items() if key not in resources['plan']['removed_streams']}
    if support_lifecycle:
        lifecycle=proof.setdefault('resource_lifecycle',dict(new_streams={},removed_streams={}))
        for key,path in support_delta['added'].items():
            lifecycle['new_streams'][key]=dict(owner_id=root,path=path,kind='Configuration',codec='VendorSupport')
        for key,path in support_delta['removed'].items():
            lifecycle['removed_streams'][key]=dict(owner_id=root,path=path,kind='Configuration',codec='VendorSupport',reason='retired-feature')
        proof['removed_records']=sorted(set(proof['removed_records'])|support_delta['removed'].keys())
        proof['removed_resource_files']=sorted(set(proof.get('removed_resource_files',()))|set(support_delta['removed'].values())-expected.keys())
    return dict(plan=proof,data=virtual,files=expected,records=target)
