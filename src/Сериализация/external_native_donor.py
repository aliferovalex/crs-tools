"""Use verified external object bodies and branches from a native CF."""
from collections import defaultdict
from pathlib import PurePosixPath

import ibcmd_backend
import metadata_identifiers
import native_collections
import repository_cache
import xml_compare
import xml_namespaces


EDITABLE_KINDS = frozenset(('Table', 'Cube', 'DimensionTable'))
BODY_KINDS = EDITABLE_KINDS|{'ExternalDataSource'}
CREATION_OWNERS = {
    'ExternalDataSource': 'Configuration',
    'Cube': 'ExternalDataSource',
    'Table': 'ExternalDataSource',
    'DimensionTable': 'Cube',
}
SOURCE_REGISTRATIONS = ('Table','Cube')
CUBE_REGISTRATIONS = ('DimensionTable','Form')


def cube_path(path):
    parts = PurePosixPath(path).parts
    return path.endswith('.xml') and len(parts)==4 and parts[0]=='ExternalDataSources' and parts[2]=='Cubes'


def declaration_path(path):
    parts = PurePosixPath(path).parts
    return (path.endswith('.xml') and parts[0]=='ExternalDataSources'
            and (len(parts)==4 and parts[2] in ('Tables','Cubes')
                 or len(parts)==6 and parts[2]=='Cubes' and parts[4]=='DimensionTables'))


def workspace_bodies(data, owners, changed_files):
    bodies = {}
    for oid in owners:
        definition = data['objects'][oid]['definition']
        if definition and definition['kind'] in EDITABLE_KINDS and definition['path'] in changed_files:
            bodies[oid] = definition['path']
    return bodies


def stored_workspace_bodies(data, frozen, structure, owners, changed_files):
    """Bind whole edited declarations by UUID across verified stored paths."""
    from partial_compilation import frozen_file

    bodies={}
    previous=data['objects']
    current=structure['data']['objects']
    files=structure['files']
    plan=structure['plan']

    def original(path):
        return frozen_file(frozen,path,data['files'][path]).read_bytes()

    for oid in owners&previous.keys()&current.keys():
        old,new=previous[oid],current[oid]
        prior,final=old['definition'],new['definition']
        if (not prior or not final or prior['kind'] not in EDITABLE_KINDS or prior['kind']!=final['kind']
                or old['parent_id']!=new['parent_id'] or old['class_id']!=new['class_id']):
            continue
        path=final['path']
        if path in changed_files and not xml_compare.file_equal(path,original(prior['path']),files[path]):
            bodies[oid]=path
    rebindings=default_form_rebindings(previous,current,files,plan['new_ids'],plan['removed_ids'])
    return (bodies|provider_bodies(previous,current,owners,files,original,plan['new_ids'],plan['removed_ids'])
            |{oid:current[oid]['definition']['path'] for oid in rebindings})


def default_form_rebindings(source, target, files, new, removed):
    """Resolve the old and new UUIDs for each retained named default form."""
    from external_form_creation import default_form_names

    retired = {(source[oid]['parent_id'], definition['path']):oid for oid in removed
               if (definition := source[oid]['definition']) and definition['kind'] == 'Form'}
    result = {}
    for oid in new:
        row = target[oid]
        parent, definition = row['parent_id'], row['definition']
        if not definition or definition['kind'] != 'Form':
            continue
        former = retired.get((parent, definition['path']))
        if former is None:
            continue
        previous = source[parent]['definition']
        current = target[parent]['definition']
        if not current or current != previous or current['kind'] not in EDITABLE_KINDS:
            continue
        path = current['path']
        if path in files:
            for role,name in default_form_names(path,files[path]).items():
                if definition['name']==name:
                    result.setdefault(parent,{})[role] = former,oid
    return result


def registration_content(raw, names):
    """Keep the declaration except for the stored registrations being projected."""
    text=raw.decode('utf-8-sig')
    tree,scopes=xml_namespaces.parse(text)
    children=tree[0].find('{*}ChildObjects')
    if children is not None:
        children[:]=[node for node in children if node.tag.rsplit('}',1)[-1] not in names]
        if not len(children) and not children.attrib and not (children.text or '').strip():
            tree[0].remove(children)
    return xml_namespaces.render(tree,text,scopes).encode('utf-8')


def provider_orders(source, target, candidates, files, original, new, removed):
    """Detect permutations of retained provider registrations by whole XML."""
    changed_membership={target[oid]['parent_id'] for oid in new}|{source[oid]['parent_id'] for oid in removed}

    def orders(raw):
        tree,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        return [[node.text for node in tree[0].findall(f'{{*}}ChildObjects/{{*}}{kind}')]
                for kind in SOURCE_REGISTRATIONS]

    result={}
    for oid in (candidates&source.keys()&target.keys())-changed_membership:
        prior=source[oid]['definition']
        final=target[oid]['definition']
        if not prior or prior!=final or final['kind']!='ExternalDataSource':
            continue
        path=final['path']
        if path not in files:
            continue
        previous,current=original(path),files[path]
        if previous is None or previous==current:
            continue
        prior_order,final_order=orders(previous),orders(current)
        if prior_order!=final_order and all(sorted(a)==sorted(b) for a,b in zip(prior_order,final_order)):
            pure=xml_compare.file_equal(path,registration_content(previous,SOURCE_REGISTRATIONS),
                registration_content(current,SOURCE_REGISTRATIONS))
            result[oid]=(path,pure)
    return result


def stored_projected_owner_ids(data, frozen, structure, candidates):
    """Find retained owners whose registrations can be projected from the source."""
    from partial_compilation import frozen_file

    def original(path):
        return frozen_file(frozen,path,data['files'][path]).read_bytes()

    plan=structure['plan']
    source,target=data['objects'],structure['data']['objects']
    files=structure['files']
    orders=provider_orders(source,target,candidates,files,original,plan['new_ids'],plan['removed_ids'])
    projected={oid for oid,(_,pure) in orders.items() if pure}
    relocated=plan.get('relocated_objects',{})
    if relocated and plan['removed_ids']:
        import external_form_creation

        cubes={oid for oid in candidates&source.keys() if (source[oid]['definition'] or {}).get('kind')=='Cube'}
        retained_form_moves={oid for oid,move in relocated.items()
            if source[oid]['parent_id'] in cubes and move['before']['kind']=='Form'
            and external_form_creation.relocation_properties(data,frozen,structure,oid,move) is not None}
        relocated=relocated.keys()-retained_form_moves
    return projected|projected_removal_owner_ids(source,target,candidates,files,original,
        plan['new_ids'],plan['removed_ids'],relocated)


def projected_removal_owner_ids(source, target, candidates, files, original, new, removed, relocated):
    """Select unchanged owners with removals in their projected collections."""
    if not removed:
        return set()

    labels=metadata_identifiers.class_labels()
    retired_parents={source[oid]['parent_id'] for oid in removed
                     if labels.get(source[oid]['class_id']) in ('Table','Cube','DimensionTable')}
    other_changes={target[oid]['parent_id'] for oid in new}|{source[oid]['parent_id'] for oid in relocated}
    projected=set()
    for oid in (retired_parents&candidates&target.keys())-other_changes:
        prior=source[oid]['definition']
        if not prior or prior!=target[oid]['definition']:
            continue
        names={'ExternalDataSource':SOURCE_REGISTRATIONS,'Cube':CUBE_REGISTRATIONS}.get(prior['kind'])
        path=prior['path']
        if names and path in files and xml_compare.file_equal(path,registration_content(original(path),names),
                registration_content(files[path],names)):
            projected.add(oid)
    return projected


def provider_bodies(source, target, candidates, files, original, new, removed):
    """Select whole source bodies for branch deletion, ordering or combined edits."""
    labels=metadata_identifiers.class_labels()

    def parents(records, ids):
        return {records[oid]['parent_id'] for oid in ids
                if (records[oid]['definition'] or {}).get('kind',labels.get(records[oid]['class_id']))
                in SOURCE_REGISTRATIONS}

    additions=parents(target,new)
    removals=parents(source,removed)
    orders=provider_orders(source,target,candidates,files,original,new,removed)
    bodies={oid:path for oid,(path,pure) in orders.items() if not pure}
    for oid in (additions|removals)&set(candidates)&source.keys()&target.keys():
        old,final=source[oid],target[oid]
        prior,new_definition=old['definition'],final['definition']
        if (not prior or not new_definition or new_definition['kind']!='ExternalDataSource'
                or prior['kind']!=new_definition['kind'] or old['class_id']!=final['class_id']
                or old['parent_id']!=final['parent_id']):
            continue
        path=new_definition['path']
        if path not in files:
            continue
        if oid in removals or not xml_compare.file_equal(
                path,registration_content(original(prior['path']),SOURCE_REGISTRATIONS),
                registration_content(files[path],SOURCE_REGISTRATIONS)):
            bodies[oid]=path
    return bodies


def retained_registration_owners(source, target, supplied_bodies, files, original):
    """Keep parents whose XML only spells the same stored child UUIDs differently."""
    import root_registration_edits

    renamed=defaultdict(dict)
    for oid in supplied_bodies:
        old,new=source[oid]['definition'],target[oid]['definition']
        parent=source[oid]['parent_id']
        if parent not in supplied_bodies and old['name']!=new['name']:
            renamed[parent][old['kind'],old['name']]=new['name']
    kept={}
    for oid,aliases in renamed.items():
        old=source[oid]['definition']
        new=target[oid]['definition']
        if not old or old!=new or old['kind'] not in EDITABLE_KINDS|{'ExternalDataSource'}:
            continue
        path=new['path']
        before=original(path)
        if before is not None and path in files and root_registration_edits.registration_names_equal(
                before,files[path],path,oid,new['kind'],aliases):
            kept[oid]=path
    return kept


def stored_registration_owners(data, frozen, structure, supplied_bodies):
    from partial_compilation import frozen_file

    def original(path):
        row=data['files'].get(path)
        return frozen_file(frozen,path,row).read_bytes() if row is not None else None

    return retained_registration_owners(data['objects'],structure['data']['objects'],supplied_bodies,
        structure['files'],original)


def body_report(paths):
    if not paths:
        return {}
    report={'supplied_external_bodies':sorted(paths)}
    tables=sorted(oid for oid,path in paths.items() if declaration_path(path) and not cube_path(path))
    if tables:
        report['supplied_external_tables']=tables
    return report


def reviewed_bodies(review):
    legacy=review.get('supplied_external_tables',[])
    values=review.get('supplied_external_bodies',legacy)
    if not isinstance(values,list) or any(not isinstance(oid,str) for oid in values) or len(values)!=len(set(values)):
        raise ValueError('Invalid supplied external body record list')
    if not isinstance(legacy,list) or any(not isinstance(oid,str) or oid not in values for oid in legacy):
        raise ValueError('Invalid supplied external table record list')
    return values


def copy_body_report(review, receipt):
    bodies=reviewed_bodies(review)
    if bodies:
        receipt['supplied_external_bodies']=bodies
    if review.get('supplied_external_tables'):
        receipt['supplied_external_tables']=review['supplied_external_tables']


def verify_workspace_paths(body_paths, objects):
    from object_xml_changes import metadata_path

    headers = {oid:docs[0] for oid,docs in objects.items()}
    for oid, path in body_paths.items():
        if metadata_path(headers,oid)!=path:
            kind='cube' if cube_path(path) else 'table'
            raise ValueError('External '+kind+' path changed; refresh partial basis: '+oid)


def verify_collections(before, after, platform, body_ids, rows, *, registered=None, removed=()):
    registered=registered or {}
    labels = metadata_identifiers.class_labels()
    children = {oid:{} for oid in body_ids}
    for oid, row in rows.items():
        if row['parent_id'] in children and oid not in removed:
            children[row['parent_id']][oid] = row['class_id']
    for oid in sorted(body_ids):
        kind = labels[rows[oid]['class_id']]
        if kind not in BODY_KINDS:
            raise ValueError('resource_cf record is not a supported external object')
        target=registered.get(oid,before[oid])
        stable_classes=None
        if oid in registered:
            _,source,_=native_collections.groups(before[oid],oid,kind,platform)
            _,planned,_=native_collections.groups(target,oid,kind,platform)
            _,supplied,_=native_collections.groups(after[oid],oid,kind,platform)
            if supplied!=planned:
                raise ValueError('Supplied external body differs from the planned child registrations: '+oid)
            stable_classes={cls for cls,members in planned.items() if source.get(cls)==members}
        native_collections.verify(target,after[oid],oid,kind,platform,children[oid],classes=stable_classes)


def creations(data, structure, *, supplied_owners=()):
    """Resolve the roots of new branches from the reviewed partial lifecycle."""
    plan = structure['plan']
    root_plan=plan.get('root_registrations',{}).get('ExternalDataSource',{})
    result = creation_owners(data['objects'],structure['data']['objects'],plan['new_ids'],
        opaque_root_sources=set(root_plan.get('after',())),supplied_owners=supplied_owners)
    if not set(result.values()) <= set(plan['owner_ids']):
        raise ValueError('New external branch requires the current whole owner declaration')
    return result


def creation_owners(source, target, new_ids, *, opaque_root_sources=(), supplied_owners=()):
    """Resolve roots of new branches with existing owners."""
    parents_with_new_children = {target[oid]['parent_id'] for oid in new_ids}
    result = {}
    for oid in new_ids:
        row = target[oid]
        parent = row['parent_id']
        kind = row['definition']['kind']
        # A source with inline functions only still uses the dedicated
        # function donor and compiles the source's remaining properties.
        if kind == 'ExternalDataSource' and oid not in parents_with_new_children:
            continue
        if parent not in source:
            continue
        owner = source[parent]['definition']
        owner_kind = CREATION_OWNERS.get(kind)
        if kind == 'Form' and parent in supplied_owners and owner and owner['kind'] in EDITABLE_KINDS:
            owner_kind = owner['kind']
        if not owner_kind:
            continue
        if owner is None and kind=='ExternalDataSource' and oid in opaque_root_sources:
            result[oid]=parent
            continue
        if not owner or owner['kind'] != owner_kind:
            continue
        previous,current=source[parent],target[parent]
        final=current['definition']
        if (not final or final['kind']!=owner_kind or previous['parent_id']!=current['parent_id']
                or previous['class_id']!=current['class_id'] or (final!=owner and parent not in supplied_owners)):
            raise ValueError('New external branch requires a whole declaration of the same owner')
        result[oid] = parent
    return result


def branch_removals(objects, removed, owners):
    """Find removed registrations and the complete source subtrees they own."""
    roots={}
    labels=metadata_identifiers.class_labels()
    for oid in removed:
        row=objects[oid]
        parent=row['parent_id']
        if parent not in owners:
            continue
        kind=row['definition']['kind'] if row['definition'] else labels.get(row['class_id'],'')
        if kind.endswith('Form') or CREATION_OWNERS.get(kind)==objects[parent]['definition']['kind']:
            roots[oid]=parent
    if not roots:
        return roots,set()

    children=defaultdict(set)
    for oid,row in objects.items():
        children[row['parent_id']].add(oid)
    members=set(roots)
    pending=list(roots)
    while pending:
        descendants=children[pending.pop()]-members
        if not descendants<=removed:
            raise ValueError('Deleted external branch retains a child UUID')
        members.update(descendants)
        pending.extend(descendants)
    return roots,members


def has_workspace_form_edits(data, snapshot):
    """Detect a changed external declaration with an explicitly edited form file."""
    changed={path for path,row in snapshot.items() if row['sha256']!=data['files'].get(path,{}).get('sha256')}
    candidates={oid for path in changed for oid in data['files'].get(path,{}).get('owner_ids',())}
    owners=workspace_bodies(data,candidates,changed)
    if not owners:
        return False
    for row in data['objects'].values():
        definition=row['definition']
        if row['parent_id'] in owners and definition and definition['kind']=='Form':
            path=definition['path']
            if changed.intersection((path,path[:-4]+'/Ext/Form.xml',path[:-4]+'/Ext/Form/Module.bsl')):
                return True
    return False


def existing_forms(source, target, candidates, files, form_owners):
    """Resolve managed forms with an unchanged UUID and owner."""
    routes={}
    for oid in set(candidates)&source.keys()&target.keys():
        old,new=source[oid],target[oid]
        if old['parent_id'] not in form_owners or old['parent_id']!=new['parent_id']:
            continue
        prior,final=old['definition'],new['definition']
        if not prior or not final or prior['kind']!='Form' or final['kind']!='Form':
            continue
        path=final['path']
        if path not in files:
            continue
        node=xml_namespaces.parse(files[path].decode('utf-8-sig'))[0][0]
        if node.findtext('{*}Properties/{*}FormType')=='Managed':
            routes[oid]=(prior['path'],path)
    return routes


def existing_form_records(routes, files, original, *, retargeted=()):
    """Select declaration and embedded stream changes independently."""
    bodies=set()
    streams=set()
    for oid,(old,new) in routes.items():
        if not xml_compare.file_equal(new,original(old),files.get(new)):
            bodies.add(oid)
        key=oid+'.0'
        if key in retargeted or any(
                not xml_compare.file_equal(new[:-4]+suffix,original(old[:-4]+suffix),files.get(new[:-4]+suffix))
                for suffix in ('/Ext/Form.xml','/Ext/Form/Module.bsl')):
            streams.add(key)
    owners=bodies|{key.partition('.')[0] for key in streams}|{oid for oid,(old,new) in routes.items() if old!=new}
    return {oid:routes[oid] for oid in owners},bodies,streams


def partial_existing_forms(data, frozen, structure, form_owners):
    from partial_compilation import frozen_file

    def original(path):
        row=data['files'].get(path)
        return frozen_file(frozen,path,row).read_bytes() if row is not None else None

    plan=structure['plan']
    routes=existing_forms(data['objects'],structure['data']['objects'],
        plan['object_ids'],structure['files'],form_owners)
    return existing_form_records(routes,structure['files'],original,
        retargeted=plan.get('form_type_retargets',{}).keys()|plan.get('form_path_retargets',{}).keys())


def unchanged_form_records(forms, bodies, streams):
    return (forms.keys()-bodies)|({oid+'.0' for oid in forms}-streams)


def opaque_root_additions(data, created):
    root=data['root_id']
    if data['objects'][root]['definition'] is not None:
        return set()
    return {oid for oid,parent in created.items() if parent==root}


def creation_members(objects, files, additions, new_ids):
    """Include all new descendants supported by the native branch route."""
    children = defaultdict(list)
    for oid in new_ids:
        children[objects[oid]['parent_id']].append(oid)
    members = dict(additions)
    pending = list(additions)
    while pending:
        parent = pending.pop()
        definition = objects[parent]['definition']
        parent_kind = definition['kind']
        if parent_kind == 'Form':
            node = xml_namespaces.parse(files[definition['path']].decode('utf-8-sig'))[0][0]
            if node.findtext('{*}Properties/{*}FormType') != 'Managed':
                raise ValueError('New external branches support managed forms')
        for oid in children[parent]:
            kind = objects[oid]['definition']['kind']
            if kind != 'Form' and CREATION_OWNERS.get(kind) != parent_kind:
                raise ValueError('Unsupported stored child in a new external branch: '+kind)
            members[oid] = parent
            pending.append(oid)
    return members


def creation_help(objects, files, created):
    """Bind whole Help bundles of new managed forms to their native slots."""
    import object_resources
    import opaque_help

    routes = {}
    for oid in created:
        definition = objects[oid]['definition']
        if definition['kind'] != 'Form':
            continue
        path = definition['path'].removesuffix('.xml')+'/Ext/Help.xml'
        if path not in files:
            continue
        key, route = opaque_help.canonical_route(oid, 'Form', definition['name'], path)
        if not object_resources.empty_file(route, files[path]):
            routes[key] = dict(route, outputs={path})
    if routes:
        by_path = {row['path']: row for row in routes.values()}
        for path in files:
            prefix, separator, _ = path.partition('/Ext/Help/')
            if separator and (route := by_path.get(prefix+'/Ext/Help.xml')) is not None:
                route['outputs'].add(path)
    return routes


def compilation_paths(objects, ids, *, help_routes=None):
    """Keep declarations and embedded managed-form files out of bootstrap."""
    paths = {path for route in (help_routes or {}).values() for path in route['outputs']}
    for oid in ids:
        definition = objects[oid]['definition']
        path = definition['path']
        paths.add(path)
        if definition['kind'] == 'Form':
            layout = path.removesuffix('.xml')+'/Ext/Form'
            paths.update((layout+'.xml',layout+'/Module.bsl'))
    return paths


def dependency_owners(data, frozen, structure, members, source, platform):
    """Resolve existing owners of references in a supplied native branch."""
    if not members:
        return []
    import bootstrap_context

    virtual,files=structure['data'],structure['files']
    root=data['root_id']
    if virtual['objects'][root]['definition'] is None:
        body=ibcmd_backend.read_records(source,{root})[root]
        virtual,files=bootstrap_context.root_context_inputs(virtual,body,platform,files,with_dependencies=False)
    selection=bootstrap_context.Selection(virtual,frozen,(),files,include_root=False)
    for path in sorted(compilation_paths(virtual['objects'],members)):
        if path.endswith('.xml') and path in files:
            selection.scan(files[path].decode('utf-8-sig'),path)
    return sorted((selection.used & data['objects'].keys()) - {root})


def ordered_registrations(original, kind, before, names, children, source, target):
    """Bind old and new names to UUIDs before applying an explicit order."""
    prior_names=[node.text for node in original.findall(f'{{*}}ChildObjects/{{*}}{kind}')]
    if len(prior_names)!=len(before) or len(set(prior_names))!=len(prior_names):
        raise ValueError('External source XML differs from its ordered native registrations')
    source_names=dict(zip(before,prior_names))
    for oid,name in source_names.items():
        declaration=source[oid]['definition']
        if declaration is not None and declaration['name']!=name:
            raise ValueError('External source XML names differ from its ordered native UUIDs')
    members={}
    for oid in children:
        row=target.get(oid)
        if row is None:
            raise ValueError('External branch registrations contain undeclared changes')
        definition=row['definition']
        name=definition['name'] if definition is not None else source_names[oid]
        members[name]=oid
    if len(members)!=len(children) or len(names)!=len(members) or set(names)!=members.keys():
        raise ValueError('External branch registrations contain undeclared changes')
    return [members[name] for name in names]


def register_lifecycle(before, platform, objects, target, files, additions, removals=None, *, original, ordered=()):
    """Project declared child registrations onto the saved source definitions."""
    added = defaultdict(lambda: defaultdict(list))
    removed = defaultdict(lambda: defaultdict(set))
    for child, parent in additions.items():
        added[parent][target[child]['class_id']].append(child)
    for child, parent in (removals or {}).items():
        removed[parent][objects[child]['class_id']].add(child)
    parents=added.keys()|removed.keys()|set(ordered)
    old_children = defaultdict(dict)
    for child, row in objects.items():
        if row['parent_id'] in parents:
            old_children[row['parent_id']][child] = row['class_id']
    bodies = {}
    for parent in parents:
        kind = objects[parent]['definition']['kind']
        use_target_order=parent in ordered or kind in BODY_KINDS
        classes=added[parent].keys()|removed[parent].keys()
        _, groups, _ = native_collections.groups(before[parent],parent,kind,platform,classes)
        if use_target_order:
            classes|={cls for cls,members in groups.items() if members}
            old_path=objects[parent]['definition']['path']
            source_declaration=xml_namespaces.parse(original(old_path).decode('utf-8-sig'))[0][0]
        path = target[parent]['definition']['path']
        declaration = xml_namespaces.parse(files[path].decode('utf-8-sig'))[0][0]
        orders = {}
        compiled_members = {}
        for cls in classes:
            new_ids=added[parent][cls]
            old_ids=groups.get(cls,[])
            deleted_ids=removed[parent][cls]
            if not deleted_ids<=set(old_ids):
                raise ValueError('External removal lacks a source registration: '+parent)
            member=target[new_ids[0]] if new_ids else objects[old_ids[0]]
            if member['definition'] is None:
                from native_streams import family

                member_kind=family(metadata_identifiers.class_labels()[cls])
            else:
                member_kind=member['definition']['kind']
            names = [row.text for row in declaration.findall(f'{{*}}ChildObjects/{{*}}{member_kind}')]
            retained=[child for child in old_ids if child not in deleted_ids]
            compiled_members.update(dict.fromkeys(new_ids,cls))
            if use_target_order:
                orders[cls]=ordered_registrations(
                    source_declaration,member_kind,old_ids,names,retained+new_ids,objects,target)
                continue
            new_names = {target[child]['definition']['name']: child for child in new_ids}
            if (len(set(names)) != len(names) or not new_names.keys() <= set(names)
                    or len(names) != len(retained) + len(new_names)):
                raise ValueError('External branch registrations contain undeclared changes')
            previous = iter(retained)
            order = [new_names[name] if name in new_names else next(previous) for name in names]
            for name, child in zip(names, order):
                definition = target.get(child, {}).get('definition') or objects.get(child, {}).get('definition')
                if definition and definition['name'] != name:
                    raise ValueError('External branch creation changes retained member order')
            orders[cls] = order
        if any(groups.get(cls)!=members for cls,members in orders.items()):
            bodies[parent] = native_collections.replace_members(
                before[parent],parent,kind,platform,old_children[parent],orders,compiled_members)
    return bodies


def register_stored_lifecycle(before, platform, data, frozen, structure, additions, removals, ordered):
    from partial_compilation import frozen_file

    def original(path):
        return frozen_file(frozen,path,data['files'][path]).read_bytes()

    return register_lifecycle(before,platform,data['objects'],structure['data']['objects'],structure['files'],
        additions,removals,ordered=ordered,original=original)


def collection_position_ids(before, projected, objects, platform):
    """Find source children whose position in a verified native group changed."""
    moved=set()
    for oid in projected:
        kind=objects[oid]['definition']['kind']
        if kind not in BODY_KINDS:
            continue
        prior=native_collections.groups(before[oid],oid,kind,platform)[1]
        final=native_collections.groups(projected[oid],oid,kind,platform)[1]
        for cls,children in final.items():
            old={child:index for index,child in enumerate(prior.get(cls,()))}
            moved.update(child for index,child in enumerate(children) if child in old and old[child]!=index)
    return moved


def merge_root_registrations(current, donor, root, platform, additions):
    """Keep the other collections from ordinary compilation."""
    cls=metadata_identifiers.class_id('ExternalDataSource')
    _, groups, _=native_collections.groups(current,root,'Configuration',platform,{cls})
    _, proven, _=native_collections.groups(donor,root,'Configuration',platform,{cls})
    desired=proven.get(cls,[])
    original=[oid for oid in desired if oid not in additions]
    if not additions<=set(desired) or groups.get(cls) not in (original,desired):
        raise ValueError('Compiled root changed the verified external source registrations')
    children={key:kind for kind,members in groups.items() for key in members}
    return native_collections.replace_members(
        current,root,'Configuration',platform,children,{cls:desired},dict.fromkeys(additions,cls))


def without_root_registrations(raw, names):
    """Project donor source registrations out of the compiler's root XML."""
    text=raw.decode('utf-8-sig')
    tree,scopes=xml_namespaces.parse(text)
    children=tree[0].find('{*}ChildObjects')
    removed=[node for node in children.findall('{*}ExternalDataSource') if node.text in names]
    if len(removed)!=len(names) or {node.text for node in removed}!=names:
        raise ValueError('Missing external source registrations in complete root XML')
    for node in removed:
        children.remove(node)
    return xml_namespaces.render(tree,text,scopes).encode('utf-8')


def root_compilation_projection(data, frozen, structure, additions, members):
    """Keep independent root edits in scope while compiling ordinary XML."""
    root=data['root_id']
    added={oid for oid,parent in additions.items() if parent==root}
    if not added or data['objects'][root]['definition'] is None:
        return structure
    import partial_compilation
    import xml_compare

    objects=structure['data']['objects']
    path=data['objects'][root]['definition']['path']
    source=partial_compilation.frozen_file(frozen,path,data['files'][path]).read_bytes()
    files=structure['files']
    projected=without_root_registrations(files[path],{objects[oid]['definition']['name'] for oid in added})
    if xml_compare.file_equal(path,source,projected):
        return structure
    excluded=set(added)
    descendants=defaultdict(list)
    for oid,parent in members.items():
        descendants[parent].append(oid)
    pending=list(added)
    while pending:
        branch_children=descendants[pending.pop()]
        excluded.update(branch_children)
        pending.extend(branch_children)
    plan=structure['plan']
    carried=plan.get('carried_collections',{})
    cls=metadata_identifiers.class_id('ExternalDataSource')
    retained=carried.get(root,{}).keys()-{cls}
    adapted={oid:groups for oid,groups in carried.items() if oid!=root}
    if retained:
        adapted[root]={key:carried[root][key] for key in retained}
    return dict(structure,files=files|{path:projected},
        data=dict(structure['data'],objects={oid:row for oid,row in objects.items() if oid not in excluded}),
        plan=dict(plan,carried_collections=adapted))


def project_compiled_root(source, body, root, platform, removed):
    """Remove only donor registrations for verifying ordinary compiler proofs."""
    cls=metadata_identifiers.class_id('ExternalDataSource')
    _, groups, _=native_collections.groups(body,root,'Configuration',platform)
    children={oid for members in groups.values() for oid in members}
    projected=native_collections.project_root_members(body,root,platform,children-removed)
    _, original, _=native_collections.groups(source,root,'Configuration',platform)
    expected={oid:kind for kind,members in original.items() for oid in members}
    restored,_=native_collections.preserve(source,projected,root,'Configuration',platform,expected,classes={cls})
    return restored


def read(source, root, platform, body_ids, rows, read_source, *, created=(), created_help=(), registered=None,
         removed=(), removed_records=(), forms=(), form_bodies=(), form_streams=()):
    """Verify the owner chains and copy only the selected native records."""
    labels = metadata_identifiers.class_labels()
    selected = body_ids | set(created) | set(forms)
    parents = {}
    for oid in selected:
        child = oid
        seen = set()
        while child!=root:
            if child not in rows or child in seen:
                raise ValueError('resource_cf external table has no verified owner chain')
            seen.add(child)
            row = rows[child]
            parents[child] = (row['parent_id'], row['class_id'])
            child = parents[child][0]
    bodies = ibcmd_backend.read_records(source, {'root','versions',root} | parents.keys())
    # Designer writes the root with a final separator. Stock ibcmd emits
    # the same two fields without it.
    root_record = bodies['root'].rstrip()
    if root_record.endswith(b',}'):
        root_record = root_record[:-2]+b'}'
    if str(ibcmd_backend.root_identity(root_record))!=root:
        raise ValueError('resource_cf belongs to another configuration root')
    for child, (parent, cls) in parents.items():
        kind = labels[rows[parent]['class_id']]
        _, registrations, _ = native_collections.groups(bodies[parent],parent,kind,platform,{cls})
        if child not in registrations.get(cls,()):
            raise ValueError('resource_cf omitted a selected external table registration: '+child)
    existing = body_ids-set(created)
    original = read_source(existing) if existing else {}
    versions = repository_cache.versions(bodies['versions'])
    streams = {name for name in versions if name.partition('.')[0] in created and '.' in name}
    if removed_records or created:
        with ibcmd_backend.open_compiler_image(source) as image:
            if any(key in image or key in versions for key in removed_records):
                raise ValueError('Supplied external CF retains a removed branch record')
            if created and streams != {name for name in image if name.partition('.')[0] in created and '.' in name}:
                raise ValueError('Supplied external CF stream inventory differs from its versions')
    if not selected<=versions.keys():
        raise ValueError('resource_cf omitted a selected external table version')
    verify_collections(original,bodies,platform,existing,rows,registered=registered,removed=removed)
    verify_created(bodies,platform,rows,created,streams,created_help=created_help)
    if not set(form_streams)<=versions.keys():
        raise ValueError('Supplied external CF omitted an edited form stream')
    for oid in forms:
        native_collections.groups(bodies[oid],oid,'Form',platform)
    streams.update(form_streams)
    records = body_ids | set(created) | set(form_bodies) | streams
    if streams:
        bodies.update(ibcmd_backend.read_records(source,streams))
    return {name:bodies[name] for name in records}, {name:versions[name] for name in records}


def verify_created(bodies, platform, rows, created, streams, *, created_help=()):
    """Verify complete registrations and managed-form stream ownership."""
    children = {oid:{} for oid in created}
    expected_streams = set(created_help)
    for oid in created:
        row = rows[oid]
        if row['parent_id'] in children:
            children[row['parent_id']][oid] = row['class_id']
        if row['definition']['kind']=='Form':
            expected_streams.add(oid+'.0')
    if streams != expected_streams:
        raise ValueError('New external table branch differs from verified managed form stream inventory')
    for oid, expected in children.items():
        kind = rows[oid]['definition']['kind']
        _, groups, _ = native_collections.groups(bodies[oid],oid,kind,platform,expected.values())
        actual = {child: cls for cls, values in groups.items() for child in values}
        if actual != expected:
            raise ValueError('New external table branch differs from declared child registrations: '+oid)
