"""Prepare restoring historical names without changing stored ownership."""
from collections import defaultdict, deque
from hashlib import sha256
import json
from pathlib import PurePosixPath

from crs_tools.agent.history_entries import HistoricalRestoreError, historical_entry, restore_entry
from crs_tools.exports import configuration_export
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata
from crs_tools.exports import object_xml_changes
from crs_tools.changes.native_owner_paths import child_paths
from crs_tools.changes import root_registration_edits
from crs_tools.formats import xml_namespaces


def verify_paths(states, descriptions):
    for oid,(current,historical,_,_) in states.items():
        path=PurePosixPath(current)
        parent=descriptions[oid]['parent_id']
        while parent in descriptions and parent!=native_metadata.ZERO:
            if parent in states:
                before,after,_,_=states[parent]
                if before!=after:
                    prefix=before[:-4]+'/'
                    if not current.startswith(prefix):
                        raise HistoricalRestoreError('Current path differs from the selected ancestor: '+current)
                    path=PurePosixPath(after[:-4]+'/'+current[len(prefix):])
                    break
            parent=descriptions[parent]['parent_id']
        if path.with_name(PurePosixPath(historical).name).as_posix()!=historical:
            raise HistoricalRestoreError('Select the renamed ancestor required for this historical path: '+historical)


def rename_registration(path, raw, owner, changes):
    text=raw.decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(text)
    if len(root)!=1 or root[0].get('uuid')!=owner:
        raise HistoricalRestoreError('Current declaration differs from its registration owner')
    parent=root[0]
    q=configuration_export.Q
    before=child_paths(parent,path)
    replacements={(row['kind'],row['before']):row for row in changes}
    if len(replacements)!=len(changes) or not replacements.keys()<=before.keys():
        raise HistoricalRestoreError('Current owner lacks the expected child registrations')
    names={(kind,replacements.get((kind,name),{}).get('after',name).casefold()) for kind,name in before}
    if len(names)!=len(before):
        raise HistoricalRestoreError('Historical child name collides with a current registration')
    children=parent.find(q+'ChildObjects')
    for node in children:
        row=replacements.get((node.tag.removeprefix(q),node.text))
        if row is not None:node.text=row['after']
    final=child_paths(parent,path)
    for row in changes:
        target=final.get((row['kind'],row['after']))
        if target is None or target[0]!=row['path'] or target[1].get('item_class_id')!=row['class_id']:
            raise HistoricalRestoreError('Restored name does not bind to its original owner: '+row['path'])
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def descendants(renames, descriptions):
    children=defaultdict(set)
    for oid,row in descriptions.items():
        children[row['parent_id']].add(oid)
    pending=deque(row['object_id'] for row in renames)
    found=set()
    while pending:
        new=children[pending.popleft()]-found
        found.update(new)
        pending.extend(new)
    return found


def prepare(boundary, params, historical, current, selected, *, subtree=None, roots=None):
    root_class=metadata_identifiers.class_id('Configuration')
    files,entries,states,descriptions={},[],{},{}
    rename_owners=defaultdict(list)
    renames=[]
    identity=('class_id','parent_id','owner_id')
    recreated=set(subtree['recreated_ids']) if subtree else set()
    for oid in sorted(selected):
        old,now=historical.get(oid),current.get(oid)
        if oid in recreated:
            wanted=boundary.files_at(old,boundary.number,'historical',owned_assets_only=True,verify_inverse=True)
            if files.keys()&wanted.keys():
                raise HistoricalRestoreError('Selected objects claim the same historical file')
            files.update(wanted)
            entries.append(historical_entry(oid,old,wanted))
            continue
        if old is None or now is None or now['deleted']:
            raise HistoricalRestoreError('Historical restore requires the object in both versions: '+oid)
        if (now['class_id']==root_class and subtree is None) or any(old[key]!=now[key] for key in identity):
            raise HistoricalRestoreError('Historical name restore requires the same class and owner: '+oid)
        if old['name']!=now['name'] and not params.get('restore_names'):
            raise HistoricalRestoreError('Use restore_names to restore the previous name: '+oid)
        native_context=boundary.context_at(now,boundary.current_number)
        descriptions.update(native_context['descriptions'])
        wanted,original,retained=boundary.restore_files(old,now,current_context=native_context)
        target_path,node=object_xml_changes.metadata_declaration(wanted,oid)
        original_path,_=object_xml_changes.metadata_declaration(original,oid)
        if subtree is None and boundary.collections(old)!=boundary.collections(now):
            raise HistoricalRestoreError('Historical and current stored child collections differ for '+oid)
        if files.keys()&wanted.keys():
            raise HistoricalRestoreError('Selected objects claim the same historical file')
        files.update(wanted)
        entries.append(restore_entry(boundary,old,now,wanted,original,target_path,original_path,retained))
        states[oid]=(original_path,target_path,set(original),set(wanted))
        if old['name']!=now['name']:
            row=dict(object_id=oid,kind=node.tag.removeprefix(configuration_export.Q),class_id=old['class_id'],
                before=now['name'],after=old['name'],path=target_path)
            renames.append(row)
            if now['parent_id']!=native_metadata.ZERO and now['parent_id'] not in selected:
                rename_owners[now['parent_id']].append(row)
    verify_paths(states,descriptions)

    registrations=[]
    candidates=roots if roots is not None else selected
    anchor=next((oid for oid in candidates if current[oid]['class_id']==root_class),min(candidates))
    if rename_owners:
        owners=boundary.current(set(rename_owners))
        if owners.keys()!=rename_owners.keys() or any(row['deleted'] for row in owners.values()):
            raise HistoricalRestoreError('A registration owner is unavailable')
        current=dict(current,**owners)
        anchor=min(owners)
        for owner_id,changes in sorted(rename_owners.items()):
            owner=owners[owner_id]
            if owner['class_id']==root_class:
                groups=boundary.native_root_collections(owner)
                plan=root_registration_edits.template_from_groups(groups)
                plan['collections']={row['kind']:plan['collections'].get(row['kind']) for row in changes}
                if any(not plan['collections'].get(row['kind']) or row['object_id'] not in plan['collections'][row['kind']]['before']
                       for row in changes):
                    raise HistoricalRestoreError('Native root lacks the current registration for a historical name')
                files[root_registration_edits.PLAN_FILE]=json.dumps(plan,ensure_ascii=False,indent=2).encode('utf-8')
                anchor=owner_id
                continue
            (path,before),=boundary.files_at(owner,boundary.current_number,'current-owner',declaration_only=True).items()
            registered={key:group['class_id'] for group in boundary.collections(owner) for key in group['ids']}
            if any(registered.get(row['object_id'])!=row['class_id'] for row in changes):
                raise HistoricalRestoreError('Native parent lacks the current registration for a historical name')
            after=rename_registration(path,before,owner_id,changes)
            if path in files:raise HistoricalRestoreError('Historical file overlaps a required owner declaration')
            files[path]=after
            registrations.append(dict(object_id=owner_id,file=path,before_sha256=sha256(before).hexdigest(),
                                      after_sha256=sha256(after).hexdigest()))

    source=dict(boundary.source(),objects=entries)
    if subtree is not None:
        source.update(subtree=subtree, selected_ids=sorted(roots))
    if renames:
        source.update(name_changes=renames,rename_registrations=registrations,
            previous_files=sorted(set().union(*(row[2]-row[3] for row in states.values()))),
            retained_candidates=sorted(descendants(renames,descriptions)-selected))
    return boundary.prepare(params,anchor,current,current.keys()|recreated,files,source,selected)
