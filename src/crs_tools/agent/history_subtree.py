"""Resolve exact historical and current stored subtrees before preparation."""
from crs_tools.agent.history_entries import HistoricalRestoreError
from crs_tools.formats import native_metadata
from crs_tools.exports import object_xml_changes


def collect(boundary, roots, number):
    rows = dict(roots)
    groups = {}
    contexts = {root:boundary.context_at(row,number) for root,row in roots.items()}
    pending = set(roots)
    while pending:
        for oid in pending:
            row = rows[oid]
            if boundary.history.key(row) not in boundary.history.plans:
                contexts[oid] = boundary.context_at(row,number)
            groups[oid] = {group['class_id']:list(group['ids']) for group in boundary.collections(row)
                           if group['ids']}
        members = {child for oid in pending for children in groups[oid].values() for child in children}
        missing = members-rows.keys()
        added = boundary.history.descriptions_at(missing,number,boundary.numbers)
        if added.keys() != missing:
            raise HistoricalRestoreError('Stored subtree contains unavailable descendant descriptions')
        rows.update(added)
        for oid in pending:
            for cls, children in groups[oid].items():
                if any((rows[child]['parent_id'],rows[child]['class_id']) != (oid,cls) for child in children):
                    raise HistoricalRestoreError('Stored subtree child differs from its native registration')
        pending = missing
    return rows, groups, contexts


def declaration_paths(contexts, ids):
    if not ids:
        return {}
    frames = {}
    for context in contexts.values():
        for snapshot in context['snapshots']:
            raw,_ = native_metadata.read_record(native_metadata.decode_storage(snapshot),12)
            metadata = native_metadata.Parser(raw.decode('utf-8-sig')).documents()[0]
            key = native_metadata.val(metadata[1])
            previous = frames.get(key)
            if previous is not None and native_metadata.render(previous) != native_metadata.render(metadata):
                raise HistoricalRestoreError('Current subtree has conflicting native descriptions: '+key)
            frames[key] = metadata
    return {oid:object_xml_changes.metadata_path(frames,oid) for oid in ids}


def required_root_objects(old, now, old_groups, now_groups, roots):
    shared = old.keys() & now.keys()
    if any(old[oid]['name'] != now[oid]['name'] for oid in shared):
        return set(old)
    required = roots | (old.keys() ^ now.keys())
    required.update(oid for oid in shared if old[oid]!=now[oid] or old_groups[oid]!=now_groups[oid])
    pending = list(required)
    while pending:
        oid = pending.pop()
        for rows in (old, now):
            if oid not in rows:
                continue
            parent = rows[oid]['parent_id']
            if parent in rows and parent not in required:
                required.add(parent)
                pending.append(parent)
    return required & old.keys()


def prepare(boundary, params, historical, current, roots):
    from crs_tools.agent import history_rename

    if historical.keys() != roots or current.keys() != roots or any(row['deleted'] for row in current.values()):
        raise HistoricalRestoreError('Subtree restoration requires each selected root at both versions')
    historical_root = next((oid for oid,row in historical.items() if row['parent_id']==native_metadata.ZERO),None)
    current_root = next((oid for oid,row in current.items() if row['parent_id']==native_metadata.ZERO),None)
    if historical_root != current_root:
        raise HistoricalRestoreError('Historical restore requires the same configuration root')
    old, old_groups, _ = collect(boundary,historical,boundary.number)
    now, now_groups, current_contexts = collect(boundary,current,boundary.current_number)
    recreated = old.keys()-now.keys()
    removed = now.keys()-old.keys()
    tracked = old.keys() | now.keys()
    pinned = boundary.current(tracked)
    if pinned.keys() != now.keys() or pinned != now:
        raise HistoricalRestoreError('Current subtree differs from the native graph at the selected head')

    latest = boundary.history.descriptions_at(recreated,boundary.current_number,boundary.numbers,
                                               cache=False,include_deleted=True)
    if latest.keys()!=recreated or any(not row['deleted'] for row in latest.values()):
        raise HistoricalRestoreError('Historical-only subtree UUID is not currently deleted')
    if boundary.history.descriptions_at(removed,boundary.number,boundary.numbers,cache=False):
        raise HistoricalRestoreError('A current-only subtree UUID existed outside the historical branch')

    paths = declaration_paths(current_contexts,removed)
    subtree = dict(recreated_ids=sorted(recreated),
                   removed_objects={oid:dict(path=paths[oid],object_version=now[oid]['version'])
                                    for oid in sorted(removed)},
                   child_collections={oid:dict(before=now_groups.get(oid,{}),after=groups)
                                      for oid,groups in sorted(old_groups.items())
                                      if groups != now_groups.get(oid,{})})
    selected = set(old)
    if historical_root is not None:
        selected = required_root_objects(old,now,old_groups,now_groups,roots)
        subtree['unchanged_branch_ids'] = sorted(old.keys()-selected)
    return history_rename.prepare(boundary,params,old,pinned,selected,subtree=subtree,roots=roots)
