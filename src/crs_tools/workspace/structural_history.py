"""One verified predecessor inventory per CF series. Never publish from a plan alone."""
from pathlib import Path

from crs_tools.build import ibcmd_backend
from crs_tools.cache import shared_native
from crs_tools.changes import partial_delta_inventory as inventory, native_owner_paths, partial_exchange_content as exchange
from crs_tools.formats import cf_records
from crs_tools.metadata import native_streams
from crs_tools.exports import historical_exchange, historical_types, object_rows, partial_vendor_support as vendor
from crs_tools.exports import complete_types, partial_baseline, partial_delta_export, rename_dependencies, structural_delta, xml_inventory
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import partial_delta, baseline_reader, complete_delta, environment_snapshot as snapshot, git_baseline, native_revision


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
    types = previous['type_owners']
    if parsed.types or previous['objects'].keys() != objects.keys():
        types = partial_baseline.replace_types(types, objects, parsed.types)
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
    binding = (head.git.directory,head.tree,mode,view.source_generation,*(prior[k] for k in snapshot.BINDING))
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
    if not snapshot.matches_inventory(files, prior, blocks=series.get('index_blocks')):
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
    result['type_binding'] = (source.tree, view.source_generation, view.number, view.version,
                              state['repository_id'], state['root_id'], state['platform'])
    series['structure_inventory'] = source.tree,result
    return source,result


def inputs(row, previous, current, head, seed, receipts, permitted, checked_files):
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
    source, data, links, candidates = inputs(
        row, previous, current, head, seed, receipts, permitted, checked_files)
    structure = structural_delta.plan(data, previous.state['objects'], current.state,
                                      previous, current, links, candidates, source, historical=True,
                                      module_projector=partial_delta.project_module)
    return source, data, structure, links, candidates


def project_inventory(row, previous, current, head, seed, receipts, *, permitted=(), checked_files=None):
    """Inventory proof alone does not permit publication of the other files."""
    _, data, links, _ = inputs(row, previous, current, head, seed, receipts, permitted, checked_files)
    if 'prior_dump' not in data:
        return None
    return complete_delta.revision_blocks(data['prior_dump'], previous, current,
                                          permitted=permitted, links=links)


def plan(row, previous, current, head, seed, receipts, *, permitted=(), checked_files=None):
    return _transition(row, previous, current, head, seed, receipts, permitted, checked_files)[2]


def _direct(source, data, previous, current, structure, candidates, permitted, *, pinned=None):
    """Prove context-only XML and versioned support files before choosing compiler inputs."""
    outputs, excluded = {}, set()
    if structure and not structure.moving and structure.subsystem_outputs:
        expected = structure.subsystem_outputs
        owners = {data['files'][path]['owner_ids'][0] for path in expected}
        paths = partial_delta_export.selected_outputs(data,owners)
        if paths.keys() != expected.keys() or owners & structure.parents.keys():
            raise ValueError('Ambiguous historical subsystem outputs')
        for path, oid in paths.items():
            if (data['objects'][oid]['definition']['path'] != path
                    or structure.target['objects'][oid]['definition'] != data['objects'][oid]['definition']):
                raise ValueError('Moved historical subsystem declaration')
        outputs.update(expected)
        excluded.update(owners)
    key, raw = support_change(source, data, previous, current, candidates, permitted, pinned=pinned)
    if key:
        outputs[vendor.LIST_PATH] = raw
        excluded.add(key)
    return outputs, excluded, key


def require_same_source(previous, current):
    if (not current.source_generation or previous.source_generation != current.source_generation
            or previous.header != current.header):
        raise ValueError('Inconsistent historical CF source generation or header')


def support_change(source, data, previous, current, candidates, permitted=(), *, pinned=None):
    """Prove the list against adjacent native states, including the unchanged attachment."""
    root = data['root_id']
    old, new = previous.state, current.state
    streams = old['objects'][root]['externals']
    if streams.keys() != new['objects'][root]['externals'].keys():
        raise ValueError('Unverified root attachment membership')
    changed = candidates.intersection(streams)
    if not changed:
        return None, None
    bindings = vendor.frozen_bindings(source, data['files'])
    if pinned is not None and bindings != pinned:
        raise ValueError('Historical vendor support differs from the pinned binding')
    key = bindings.get(vendor.LIST_PATH)
    if not key or key not in changed or key in permitted or not key.endswith('.4'):
        raise ValueError('Unverified structural root stream change')
    attachments = set(bindings.values()) - {key}
    if (changed & attachments
            or complete_delta.root_records(old, attachments) != complete_delta.root_records(new, attachments)):
        raise ValueError('Changed historical vendor attachment')
    if changed != {key}:
        raise ValueError('Unverified additional root stream change')
    before, after = historical_types.body_bytes(previous, key), historical_types.body_bytes(current, key)
    if streams[key] == new['objects'][root]['externals'][key]:
        raise ValueError('Historical support changed without a new token')
    if (data['entries'][key]['version'] != streams[key]
            or data['files']['Configuration.xml']['owner_ids'] != [root]):
        raise ValueError('Historical support version differs from the preceding inventory')
    return key, partial_delta._support_list(
        dict(data,vendor_support=bindings), source, new, key, before, after, candidates)


def verify_support_owner(raw, root, key):
    if vendor.root_identity(vendor.metadata_xml(raw, root)) != (root, key):
        raise ValueError('Changed historical vendor list binding')


def _stable_streams(source, data, previous, current, structure, links, keys):
    """Project independent resources without re-exporting a stable owner."""
    old, new = previous.state, current.state
    groups = links.groups(keys)
    selected = {}
    for oid, streams in groups.items():
        if oid in keys or oid == data['root_id'] or (structure and (
                oid in structure.parents or oid in structure.moving)):
            continue
        record = old['objects'][oid]
        after = new['objects'][oid]
        if (record['parent_id'] != data['root_id'] or record['class_id'] != after['class_id']
                or record['parent_id'] != after['parent_id']
                or record['externals'].keys() != after['externals'].keys()
                or old['entries'][oid] != new['entries'][oid]):
            continue
        definition = data['objects'][oid]['definition']
        if not definition or not streams <= record['externals'].keys():
            continue
        if definition['kind'] == 'ExchangePlan' and streams == {oid+exchange.SUFFIX}:
            selected[oid] = streams
            continue
        if not structure or structure.moving:
            continue
        routes = native_streams.routes(definition['kind'])
        if all(
                k.partition('.')[0] == oid and routes.get('.'+k.partition('.')[2],{}).get('codec') == 'Module'
                for k in streams):
            selected[oid] = streams
    if not selected:
        return {}
    streams = set().union(*selected.values())
    paths = structural_delta.stream_owners(data, source, previous, current, selected.keys(), streams)
    outputs = {}
    for oid, members in selected.items():
        definition = data['objects'][oid]['definition']
        path = definition['path']
        for key in members:
            if old['objects'][oid]['externals'][key] == new['objects'][oid]['externals'][key]:
                raise ValueError('Changed historical stream under unchanged token')
            if definition['kind'] == 'ExchangePlan' and key == oid+exchange.SUFFIX:
                name = path[:-4]+exchange.CONTENT_PATH
                entry = data['entries'][key]
                if (paths.get(name) != key or entry['outputs'] != [name] or entry['owner_id'] != oid
                        or data['entries'][oid]['version'] != old['objects'][oid]['local']
                        or entry['version'] != old['objects'][oid]['externals'][key]):
                    raise ValueError('Unverified exchange content output')
                prior = frozen_bytes(source,name,data['files'][name])
                outputs[name] = historical_exchange.project(previous,current,key,name,prior)
                continue
            name, raw = partial_delta.module_file(data,key,historical_types.body_bytes(previous,key),
                                                   historical_types.body_bytes(current,key),source)
            route = native_streams.module_source_path(name)
            if (not route or route[0] != path or paths.get(name) != key
                    or data['entries'][key]['outputs'] != [name] or not raw.decode('utf-8-sig')):
                raise ValueError('Unverified historical module output')
            outputs[name] = raw
    keys.difference_update(streams)
    return outputs


def _pinned_dependencies(head, structure, target, changes, platform):
    dependents = structure.dependents
    if not dependents:
        return

    keys = set(dependents.keys.values())
    claims = partial_delta_export.selected_outputs(target, keys)
    if claims != partial_delta_export.selected_outputs(dependents.data, keys):
        raise ValueError('Changed dependent file ownership')
    actual = {}
    head.read_files({p:target['files'][p] for p in claims}, actual.__setitem__)

    def pinned(pending):
        return {p:actual[p] for p,key in claims.items() if key in pending}

    # Include context-only edits even when their own record did not change.
    expected = dependents.apply(structure.target, changes, platform, pinned)
    for path, original in dependents.originals.items():
        raw = changes.get(path, expected.get(path,original))
        if raw != actual[path]:
            raise ValueError('Dependent XML differs from pinned target: '+path)
        if raw != original:
            changes[path] = raw


def _check_targets(data, structure, changes, target):
    """Prove every added file against its native producer, independently of Git diff."""
    incoming = structure.links.after.keys() - structure.links.before.keys()
    projected = incoming - structure.modules.incoming.keys()
    paths = partial_delta_export.selected_outputs(target,projected) if projected else {}
    if (paths.keys() | structure.modules.outputs.keys() != changes.keys() - data['files'].keys() - set(structure.paths.values())
            or not paths.keys().isdisjoint(structure.discarded)):
        raise ValueError('Unverified historical addition paths')
    if structure.moving:
        moved = partial_delta_export.selected_outputs(target,structure.moving)
        if (moved != partial_delta_export.selected_outputs(structure.target,structure.moving)
                or moved.keys() != set(structure.paths.values()) or not moved.keys().isdisjoint(paths)
                or structure.paths.keys() & target['files'].keys()):
            raise ValueError('Unverified mixed move destinations')
        rename_dependencies.verify_references(changes, moved.keys() | paths.keys(), structure.former_names)
    for oid, definition in structure.added.items():
        if definition != target['objects'][oid]['definition']:
            raise ValueError('Historical added declaration differs from target coverage')
    for key in projected:
        if target['entries'][key]['owner_id'] != structure.links.after[key]:
            raise ValueError('Foreign incoming native stream')


def project_transition(row, previous, current, head, seed, receipts, config, *, permitted=(),
                       checked_files=None, final_files=None, pinned=None):
    """Project adjacent states, including edits to objects absent at the pinned head."""
    source, data, structure, links, candidates = _transition(
        row, previous, current, head, seed, receipts, permitted, checked_files)
    require_same_source(previous, current)
    added = links.after.keys() - links.before.keys()
    removed = links.before.keys() - links.after.keys()
    if structure:
        structure.require_projectable(historical=True)
    if (added or removed) and not structure:
        raise ValueError('Unverified stream change on existing historical object')
    keys = {k for k in candidates if previous.state['entries'][k] != current.state['entries'][k]}
    direct, excluded, support = _direct(source,data,previous,current,structure,candidates,permitted,pinned=pinned)
    if structure:
        complete_delta.combine(direct, structure.modules.outputs)
    keys.difference_update(excluded)
    complete_delta.combine(direct, _stable_streams(source,data,previous,current,structure,links,keys))
    if support and not structure and final_files is None and keys <= current.state['objects'].keys():
        documents = object_rows.document_additions(config, source, data, previous, current, keys, receipts)
        if documents is not None:
            complete_delta.combine(direct, documents)
            keys.clear()
    if final_files is not None and not structure:
        if data['files'].keys() != final_files.keys():
            raise ValueError('Unverified final CF membership')
        if any(frozen_bytes(head,p,final_files[p]) != raw for p,raw in direct.items()):
            raise ValueError('Historical root differs from final XML')
        return None, {}
    target = {}
    if final_files is not None and (added or removed):
        # The final basis has already passed conversion. Bind its paths to this
        # receipt instead of running the compiler again or trusting a Git diff.
        target = _bindings(head, data, xml_inventory.identities(final_files), current.state)
        outputs = partial_delta_export.selected_outputs(target, keys | added | structure.moving | structure.parents.keys())
        for key, path in structure.modules.incoming.items():
            if outputs.get(path) != key or target['entries'][key]['outputs'] != [path]:
                raise ValueError('Unverified final module binding: '+path)
        changes = {p:frozen_bytes(head, p, final_files[p]) for p in outputs if p not in direct}
        if structure.moving:
            inventory.verify_subtrees(current.state['objects'], structure.moving | structure.added.keys(),
                                      current, target['objects'], changes, current.state['platform'])
            _pinned_dependencies(head, structure, target, changes, current.state['platform'])
        if any(frozen_bytes(head,p,final_files[p]) != raw for p,raw in direct.items()):
            raise ValueError('Verified dependency differs from final XML')
    elif not (keys or (structure and (structure.added or structure.moving or structure.parents))):
        changes = {}
    else:
        if not config.get('ibcmd'):
            raise ValueError('Historical transition requires scoped XML export')
        state = dict(current.state, generation=current.source_generation)
        changes = partial_delta_export.project(
            data, state, previous.state['objects'], previous.fragment_record, current.fragment_record, keys,
            config, source, added - structure.modules.incoming.keys() if structure else added,
            removed, links.parents, links=links,
            compiler_factory=ibcmd_backend.Compiler, structure=structure, historical=True,
            type_transition=(previous, current, receipts), target_coverage=target)
    complete_delta.combine(changes,direct)
    if structure:
        structure.verify(changes)
        structure.verify_dependencies(changes)
        if added:
            _check_targets(data,structure,changes,target)
    if support:
        xml = changes.get('Configuration.xml')
        if xml is not None:
            verify_support_owner(xml, data['root_id'], support)
    if 'prior_dump' in data:
        raw, target = complete_delta.revision_blocks(
            data['prior_dump'], previous, current, permitted=permitted, links=links, support_key=support)
        if structure:
            structure.verify_sections(target, changes)
        changes[complete_delta.DUMP] = raw
    return structure, changes


def changed_streams(row, step, state, data, files, prior):
    """The selected descriptor can agree with the head but differ from its own predecessor."""
    previous = row['series'].get('native_view')
    for oid, item in step.objects.items():
        end = state['objects'].get(oid)
        actual = item['externals'].keys()
        if not end or actual != end['externals'].keys():
            return True
        if previous and previous.number == row['preceding']['number'] and previous.version == row['preceding']['repository_version']:
            old = previous.state['objects'].get(oid)
            if not old or actual != old['externals'].keys():
                return True
            continue
        if oid == state.get('root_id'):
            continue
        if prior:
            # The dump identifies the native key directly, even for nested owners.
            kind = prior[3][oid].split('.')[-2]
        else:
            definition = data['objects'][oid].get('definition')
            if not definition:
                continue
            kind = definition['kind']
        for suffix, rule in native_streams.routes(kind).items():
            if rule['codec'] == 'Module':
                present = (oid+suffix in prior[4] if prior else
                           native_streams.export_path(definition, rule) in files)
                if present != (oid+suffix in actual):
                    return True
    return False


def requires_projection(row, rows, data, state, files, names=None):
    """Receipt names select the proof to attempt. Only native records can authorize a move."""
    if row.get('verify_final'):
        return True
    for oid, item in rows.items():
        if item['deleted'] or item['own_version'] == 1 or oid not in state['objects']:
            return True
        if names is not None and oid not in names:
            return True
        if oid == state.get('root_id'):
            continue
        if names is not None:
            old = names.get(oid, '').rsplit('.', 1)[-1]
        else:
            definition = data['objects'][oid].get('definition')
            if not definition:
                continue
            if definition['path'] not in files:
                return True
            old = definition['name']
        if old and item.get('name') and old != item['name']:
            return True
    return False


def views(repository, history, row, folder, records, state, data, store, rows, *, step=None):
    series = row['series']
    if 'native' not in data:
        if isinstance(store, shared_native.SharedCache):
            context = store.history_reader(state, checkpoints='identities' in series)
        else:
            path = store if isinstance(store, Path) else store.directory/'generations'/state['generation']/'base.cf'
            context = cf_records.open_cf_records(path, expected_names=state['entries'], file_backed=True)
        data['native'] = series['resources'].enter_context(context)
    reader = data['native']
    if 'native_point' in series:
        data['bodies'] = native_revision.resume(row, state, reader)
    left = series.get('native_view')
    if row.get('verify_final'):
        if (state['repository_version'] != row['repository_version'] or row['number'] != row['head_number']
                or state.get('repository_number', row['number']) != row['number']):
            raise ValueError('Historical transition differs from pinned head')
        right = native_revision.View(state, reader, state['objects'], {}, set(xml_inventory.owners(state['objects'])),
                                     row['number'], row['repository_version'])
    else:
        live = {k:v for k,v in rows.items() if not v['deleted']}
        if step is None:
            step = native_revision.read(repository, row, folder, records, state, live, stable=False)
        right = native_revision.context(repository, history, row, folder, records, state, reader, step,
                                        removed=rows.keys()-live.keys())
    return native_revision.adjacent(repository, history, row, folder, records, right, left), right


def seed_for(row, config, data, state):
    if 'structure_inventory' in row['series']:
        return None
    if row['preceding']['coverage'] != 'complete':
        return data
    pin = data['pin']
    if (pin['cache_generation'] != state['generation']
            or any(pin[k] != state[k] for k in ('root_id','platform','repository_id','repository_version'))):
        raise ValueError('Foreign complete type inventory')
    directory = Path(config['cache_directory'])/'baselines'/pin['baseline_id']
    return baseline_reader.complete_index(directory, pin, state)


def replay(repository, history, row, config, folder, args, records, head, data, state, store, files, rows, *, step=None):
    """Verify the receipt against its predecessor even when the cumulative path diff is empty."""
    permitted = data.get('permitted', ())
    left, right = views(repository, history, row, folder, records, state, data, store, rows, step=step)
    if state['root_id'] in rows and (permitted or data.get('bindings')):
        if not data.get('origin'):
            raise ValueError('Missing historical root stream proof')
        for view in (left,right):
            if complete_delta.root_records(view.state,permitted) != {k:data['origin'][k] for k in permitted}:
                raise ValueError('Changed protected historical root attachment')
            for key, proof in complete_delta.root_records(view.state,set(data['bindings'].values())).items():
                origin = data['origin'][key]
                if proof['version']==origin['version'] and proof!=origin:
                    raise ValueError('Historical root token contradicts the origin')
    seed = seed_for(row, config, data, state)
    inputs = row, left, right, head, seed, rows
    final = row.get('verify_final')
    pinned = data.get('bindings') or data.get('vendor_support')
    if pinned and state['root_id'] in rows:
        if right.source_generation != state['generation']:
            raise ValueError('Historical support differs from the pinned generation')
        if data.get('opaque_vendor_streams'):
            pinned = {}  # No addressed change of an opaque attachment is proven.
    structure, updates = project_transition(*inputs, config, permitted=permitted, checked_files=files,
                                            pinned=pinned,
                                            final_files=data['files'] if final else None)
    if structure:
        for oid, name in structure.renamed.items():
            if rows[oid].get('name') != name:
                raise ValueError('Historical rename differs from the native name')
        for oid, definition in structure.added.items():
            if rows[oid].get('name') != definition['name']:
                raise ValueError('Historical registration differs from the native name')
    result = finish(row, args, files, updates, structure=structure, final=head if final else None,
                    final_files=data['files'] if final else None)
    data.pop('bodies', None)
    return result


def finish(row, args, files, updates, *, structure=None, additions=(), final=None, final_files=None):
    """Complete a checked projection against the immediate predecessor, without publishing a branch."""
    previous, series = row['preceding'], row['series']
    mode = previous['coverage']
    if type(files) is snapshot.HistoryInventory and not series['index_blocks'].confirmed(
            files, previous['tree'], previous):
        raise ValueError('Foreign historical CF predecessor')
    if bool(final) != bool(row.get('verify_final')):
        raise ValueError('Missing or unexpected pinned final CF tree')
    if final and not structure:
        # project_transition already proved stable membership at the pinned head.
        if updates or files.keys() != final_files.keys():
            raise ValueError('Unverified final CF membership')
        return git_baseline.history_component(row, args, final, final_files, mode), {}
    stream = series['git_history']
    updates = dict(updates)
    if final:
        added, removed = _paths(previous, files, structure, updates, series['index_blocks'])
        projected, entries = final, stream.fingerprints(updates)
    else:
        projected, added, removed = write_tree(stream, previous, files, structure, updates,
                                              index_blocks=series['index_blocks'], additions=additions)
        entries = projected.identities
    if type(files) is snapshot.HistoryInventory:
        files = series['index_blocks'].advance(files, entries, removed)
    else:
        files = {path:value for path,value in files.items() if path not in removed}
        files.update(entries)
    if added or removed:
        series.pop('stable_paths', None)
    if final and xml_inventory.identities(files) != xml_inventory.identities(final_files):
        raise ValueError('Historical transition differs from final XML')
    result = git_baseline.history_component(row, args, projected, files, mode)
    proof = {}
    if structure or added or removed:
        after = dict(result[0], tree=projected.tree)
        proof['membership_sha256'] = snapshot.membership_digest(previous, after, added, removed)
        if structure:
            proof['mode'] = 'cf_structure'
    return result, proof


def _paths(previous, files, structure, updates, index_blocks):
    """Apply one verified projection. A missing output is never a deletion instruction."""
    structure.verify(updates)
    structure.verify_dependencies(updates)
    moves = structure.paths
    retained = structure.target['files']
    removed = structure.discarded
    original = set(files)
    if (removed & updates.keys()
            or original - retained.keys() != removed | moves.keys()
            or retained.keys() - original != set(moves.values())):
        raise ValueError('Historical XML paths differ from the structural plan')
    if not snapshot.matches_inventory(files, previous, blocks=index_blocks):
        raise ValueError('Historical structural inventory differs from predecessor')
    if not structure.added and not updates.keys() <= retained.keys() | structure.modules.outputs.keys():
        raise ValueError('Unverified historical XML addition')
    return {p for p in updates if p not in files}, removed | moves.keys()


def write_tree(stream, previous, files, structure, updates, *, index_blocks=None, additions=()):
    if structure:
        added, removed = _paths(previous, files, structure, updates, index_blocks)
        moves, discarded = structure.paths.items(), structure.discarded
    else:
        added, removed = {p for p in updates if p not in files}, set()
        if added != set(additions) or (added and previous['coverage'] != 'complete'):
            raise ValueError('Unexpected historical file addition')
        moves, discarded = (), ()
    projected = stream.project(previous['tree'], updates, moves=moves, removed=discarded, files=files)
    return projected, added, removed
