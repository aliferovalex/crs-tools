"""One verified predecessor inventory per CF series. Never publish from a plan alone."""
from crs_tools.build import ibcmd_backend
from crs_tools.changes import partial_delta_inventory as inventory, native_owner_paths
from crs_tools.exports import complete_types, partial_baseline, partial_delta_export, structural_delta, xml_inventory
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import complete_delta, environment_snapshot as snapshot, git_baseline


def _bindings(source, previous, files, state):
    objects = state['objects']
    for oid in previous['objects'].keys() & objects.keys():
        if any(previous['objects'][oid][k] != objects[oid][k] for k in ('class_id','parent_id')):
            raise ValueError('Changed predecessor class or owner: '+oid)
    parsed = complete_types.Declarations(objects)
    declarations = {p:r for p,r in files.items() if complete_types.declaration(p)
                    and previous['files'].get(p,{}).get('sha256') != r['sha256']}
    if declarations:
        source.read_files(declarations, parsed.collect)
    definitions = {k:r['definition'] for k,r in previous['objects'].items()
                   if k in objects and r['definition']}
    definitions.update(parsed.definitions)
    for oid in parsed.definitions:
        if oid == state['root_id']:
            if definitions[oid]['path'] != 'Configuration.xml' or definitions[oid]['kind'] != 'Configuration':
                raise ValueError('Invalid historical root path')
            continue
        chain = native_owner_paths.owner_chain(state, oid)
        parent = definitions.get(objects[oid]['parent_id'])
        item = definitions[oid]
        if (not chain or not parent or chain[-1][1] != item['kind']
                or native_owner_paths.stored_path(parent['kind'], parent['path'], item['kind'],
                                                  item['name']) != item['path']):
            raise ValueError('Unverified historical declaration path: '+oid)
    covered = {d['path'] for d in definitions.values()}
    if len(covered) != len(definitions) or not covered <= files.keys():
        raise ValueError('Missing or ambiguous predecessor declarations')
    owners = xml_inventory.owners(objects)
    bindings = {}
    for key, entry in previous['entries'].items():
        if key not in owners or key in objects:
            continue
        if entry['owner_id'] != owners[key]:
            raise ValueError('Changed predecessor stream owner: '+key)
        for path in entry['outputs']:
            if path in files:
                if path in bindings or path in covered:
                    raise ValueError('Ambiguous historical producer: '+path)
                bindings[path] = key
    complete_types.bind_new(source, state, files, definitions, parsed, bindings)
    types = partial_baseline.replace_types(previous['type_owners'], objects, parsed.types)
    if 'ConfigDumpInfo.xml' in files:
        result = xml_inventory.complete(state, files, definitions, bindings)
    else:
        versions = cf_versions.record_versions(objects)
        entries = {}
        for key, oid in owners.items():
            prior = previous['entries'].get(key)
            paths = [definitions[key]['path']] if key in definitions else []
            if prior and prior['status'] != 'supported':
                if prior['outputs'] or paths or prior['version'] != versions[key]:
                    raise ValueError('Unverified partial coverage: '+key)
                entries[key] = dict(prior)
            else:
                entries[key] = dict(owner_id=oid, version=versions[key], outputs=paths,
                                    status='supported', reason='')
        for path, key in bindings.items():
            entries[key]['outputs'].append(path)
        result = xml_inventory.build(objects, entries, definitions, files)
    for key, entry in result['entries'].items():
        prior = previous['entries'].get(key)
        if not entry['outputs'] and (not prior or prior['outputs'] or prior['version'] != entry['version']):
            raise ValueError('Unproven missing predecessor output: '+key)
    return dict(result, type_owners=types, root_id=state['root_id'], platform=state['platform'])


def inventory_at(row, view, head, seed, permitted=(), *, checked_files=None):
    """Advance the last verified file map, or recover from the immutable end tree."""
    prior = row['preceding']
    state = view.state
    series = row['series']
    mode = prior['coverage']
    if (mode not in ('partial','complete') or prior['number'] != view.number
            or prior['repository_version'] != view.version
            or any(prior[k] != state[k] for k in ('platform','repository_id','root_id'))):
        raise ValueError('Foreign native predecessor')
    binding = (head.git.directory,head.tree,mode,*(prior[k] for k in snapshot.BINDING))
    if series.setdefault('structure_binding',binding) != binding:
        raise ValueError('Foreign structural history')
    tree, data = series.get('structure_inventory',(head.tree,seed))
    if data is None or 'type_owners' not in data:
        raise ValueError('Missing historical XML bindings')
    source = git_baseline.Tree(head.git,prior['tree'])
    if checked_files is None:
        base = xml_inventory.identities(data['files'])
        files = source.inventory_after(tree,base) if tree != source.tree else base
    else:
        files = xml_inventory.identities(checked_files)
    if len(files) != prior['files'] or snapshot.index_hash(files) != prior['index_sha256']:
        raise ValueError('Historical predecessor differs from pinned Git inventory')
    dump = complete_delta.DUMP
    if (dump in files) != (mode == 'complete'):
        raise ValueError('Unexpected predecessor coverage')
    if mode == 'complete':
        raw = frozen_bytes(source,dump,files[dump])
        prior_dump = complete_delta.blocks(raw, history=True)
        complete_delta.check_inventory(prior_dump[4], state, permitted)
        labels = prior_dump[3]
    result = _bindings(source,data,files,state)
    if mode == 'complete':
        result['prior_dump'] = prior_dump
        for oid in state['objects']:
            if labels.get(oid) != structural_delta._label(result['objects'],oid):
                raise ValueError('Wrong historical inventory name: '+oid)
    series['structure_inventory'] = source.tree,result
    return source,result


def _inputs(row, previous, current, head, seed, receipts, permitted, checked_files):
    """The target may be a transient native view with no published Git tree."""
    if (current.number != previous.number+1 or row['number'] != current.number
            or row['repository_version'] != current.version
            or any(previous.state[k] != current.state[k] for k in ('platform','repository_id','root_id'))):
        raise ValueError('Non-adjacent structural transition')
    source, data = inventory_at(row,previous,head,seed,permitted,checked_files=checked_files)
    old, new = previous.state,current.state
    left, right = old['objects'],new['objects']
    links = inventory.dependencies(left,right,new['root_id'],data['entries'])
    before = cf_versions.record_versions(left)
    after = cf_versions.record_versions(right)
    candidates = {k for k in links.before.keys() & links.after.keys()
                  if old['entries'][k] != new['entries'][k] or before[k] != after[k]}
    touched = {links.after[k] for k in candidates} | (left.keys() ^ right.keys())
    touched.update(links.after[k] for k in links.after.keys()-links.before.keys())
    touched.update(links.before[k] for k in links.before.keys()-links.after.keys())
    if not touched <= receipts.keys():
        raise ValueError('Missing historical change receipt')
    for oid, item in receipts.items():
        record = right.get(oid) or left.get(oid)
        if (not record or item['id'] != oid or item['version'] != current.number
                or item['deleted'] != (oid not in right)
                or any(record[k] != item.get(k) for k in ('class_id','parent_id')
                       if not item['deleted'] or k in item)
                or (not item['deleted'] and ((item['own_version']==1) != (oid not in left)
                    or item['local'] != repository_metadata.wire_version(record['local'])))):
            raise ValueError('Unverified structural receipt: '+oid)
    return source, data, links, candidates


def _transition(row, previous, current, head, seed, receipts, permitted, checked_files):
    source, data, links, candidates = _inputs(
        row, previous, current, head, seed, receipts, permitted, checked_files)
    structure = structural_delta.plan(data, previous.state['objects'], current.state,
                                      previous, current, links, candidates, source)
    return source, data, structure


def project_inventory(row, previous, current, head, seed, receipts, *, permitted=(), checked_files=None):
    """Inventory proof alone does not permit publication of the other files."""
    _, data, links, _ = _inputs(row, previous, current, head, seed, receipts, permitted, checked_files)
    if 'prior_dump' not in data:
        return None
    return complete_delta.revision_blocks(data['prior_dump'], previous, current,
                                          permitted=permitted, links=links)


def plan(row, previous, current, head, seed, receipts, *, permitted=(), checked_files=None):
    return _transition(row, previous, current, head, seed, receipts, permitted, checked_files)[2]


def project_rename(row, previous, current, head, seed, receipts, config, *, permitted=(), checked_files=None):
    """Return verified payloads and, for complete, their inventory. Git moves are separate."""
    source, data, structure = _transition(
        row, previous, current, head, seed, receipts, permitted, checked_files)
    if not structure or not structure.renamed or structure.links.before != structure.links.after:
        raise ValueError('Historical rename requires stable membership and stream ownership')
    if (not current.source_generation or previous.source_generation != current.source_generation
            or previous.header != current.header):
        raise ValueError('Inconsistent historical CF source generation or header')
    if not config.get('ibcmd'):
        raise ValueError('Historical rename requires scoped XML export')
    # A new version alone does not imply a new file. The exporter adds the moving
    # subtree and its registrations even when the child streams are byte-identical.
    keys = {k for k in structure.changed if previous.state['entries'][k] != current.state['entries'][k]}
    state = dict(current.state, generation=current.source_generation)
    changes = partial_delta_export.project(
        data, state, previous.state['objects'], previous.fragment_record, current.fragment_record, keys, config,
        source, set(), set(), structure.links.parents, links=structure.links,
        compiler_factory=ibcmd_backend.Compiler, structure=structure)
    if 'prior_dump' in data:
        raw, target = complete_delta.revision_blocks(
            data['prior_dump'], previous, current, permitted=permitted, links=structure.links)
        structure.verify_sections(target, changes)
        changes[complete_delta.DUMP] = raw
    return structure, changes


def write_tree(stream, previous, files, structure, updates):
    """Apply one verified projection. A missing output is never a deletion instruction."""
    structure.verify(updates)
    moves = structure.paths
    retained = structure.target['files']
    removed = structure.discarded
    if (removed & updates.keys()
            or files.keys() - retained.keys() != removed | moves.keys()
            or retained.keys() - files.keys() != set(moves.values())):
        raise ValueError('Historical XML paths differ from the structural plan')
    if len(files) != previous['files'] or snapshot.index_hash(files) != previous['index_sha256']:
        raise ValueError('Historical structural inventory differs from predecessor')
    if not structure.added and not updates.keys() <= retained.keys():
        raise ValueError('Unverified historical XML addition')
    projected = stream.project(previous['tree'], updates, moves=moves.items(), removed=removed, files=files)
    return projected, updates.keys() - files.keys(), removed | moves.keys()
