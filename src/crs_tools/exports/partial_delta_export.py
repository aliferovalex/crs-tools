"""Prove a local XML delta by exporting the same covered records in two CF fragments."""
from pathlib import Path
from tempfile import TemporaryDirectory
from crs_tools.workspace.timing import stage as timed

from crs_tools.formats import cf_records
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.compiler import ibcmd_runtime
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import compiled_metadata
from crs_tools.changes.partial_cf import ProjectionError, context, fragment_image, xml_providers
from crs_tools.metadata import native_collections
from crs_tools.changes import partial_delta_inventory as inventory
from crs_tools.repository.cf_versions import digest
from crs_tools.runtime import resource_limits as limits


def selected_outputs(data, keys):
    """Require a unique native producer for every output in this delta."""
    paths = {}
    for key in keys:
        entry = data['entries'][key]
        oid = entry['owner_id']
        owner = data['objects'].get(oid)
        if (not owner or key not in owner['entries'] or entry['status'] != 'supported'
                or not entry['outputs'] or not owner['definition']):
            raise ProjectionError('Missing covered record: ' + key)
        for name in entry['outputs']:
            if (name == 'ConfigDumpInfo.xml' or name in paths
                    or data['files'][name]['owner_ids'] != [oid]):
                raise ProjectionError('Ambiguous covered output: ' + name)
            paths[name] = key
    for key, entry in data['entries'].items():
        if key not in keys and not paths.keys().isdisjoint(entry['outputs']):
            raise ProjectionError('Another native record contributes to a selected file')
    return paths


def export_fragment(driver, folder, data, state, read, versions, bodies, keys, *, result=None):
    """No full CF is passed to the compiler, including when a local export fails."""
    fragment = folder / 'selection.cf'
    target = folder / 'xml'
    # Names of predefined values come from separate records. The compiler needs
    # these in context, but their outputs are not part of the selected delta.
    context_keys = {key for oid in bodies for key in versions[oid]['externals']
                    if key not in keys and key in data['entries']
                    and any(p.endswith('/Ext/Predefined.xml') for p in data['entries'][key]['outputs'])}
    image, objects = fragment_image(read, versions, bodies, keys | context_keys)
    cf_records.write_cf(fragment, image, file_backed=True)
    del image
    report = driver.export_configuration(fragment, target, state['platform'], allow_partial=True)
    fragment_state = dict(state, objects=objects, cf_sha256=limits.file_digest(fragment))
    view = partial.coverage(fragment_state, fragment, target, report)
    for key in keys:
        row = view['entries'][key]
        if key not in data['entries']:
            if row['owner_id'] not in versions or row['status'] != 'supported':
                raise ProjectionError('New record missing from compiler coverage: ' + key)
            continue
        expected = data['entries'][key]
        oid = expected['owner_id']
        if (row['status'] != 'supported' or row['owner_id'] != oid
                or set(row['outputs']) != set(expected['outputs'])
                or view['objects'][oid]['definition'] != data['objects'][oid]['definition']):
            raise ProjectionError('Scoped export changed identity, coverage or paths: ' + key)
    if result is not None:
        result.update(view)
        if 'ConfigDumpInfo.xml' in view['files']:
            result['dump'] = frozen_bytes(target,'ConfigDumpInfo.xml',view['files']['ConfigDumpInfo.xml'])
    paths = selected_outputs(view, keys)
    return {name: frozen_bytes(target, name, view['files'][name]) for name in paths}


def providers(data, paths, source):
    """Generated type IDs are not object IDs. Resolve names in proven source XML."""
    return xml_providers(data, (frozen_bytes(source,path,data['files'][path]) for path in paths
                                if path.endswith('.xml') and path != 'Configuration.xml'))


def inline_renames(data, key, prior, actual):
    """Match only surviving inline UUIDs. Stored registrations are checked separately."""
    from crs_tools.metadata.compiled_graph import named_features
    from crs_tools.changes.native_owner_paths import stored_qualified_name
    diff = compiled_metadata.inline_changes(prior, actual)
    prefix = stored_qualified_name(data['objects'], data['root_id'], key)
    if diff['added'] or diff['removed'] or not diff['renamed'] or not prefix:
        raise ProjectionError('Structural metadata change: ' + key)

    def paths(node):
        return {oid: '.'.join([prefix, *(v for tag, name in chain
                                        for v in (tag.removeprefix(partial.Q), name))])
                for chain, oid in named_features(dict(node=node)).items()}
    before, after = paths(prior), paths(actual)
    if before.keys() != after.keys() or not set(diff['renamed']) <= before.keys():
        raise ProjectionError('Unverified inline name change: ' + key)
    return {path: after[oid] for oid, path in before.items() if path != after[oid]}


def dependent_files(data, source, renames, changed, deleted, old, new, proofs=None):
    from crs_tools.workspace import git_baseline
    from crs_tools.changes import partial_role_rights
    from crs_tools.changes import xml_compare
    if not isinstance(source, git_baseline.Tree):
        raise ProjectionError('Inline rename requires an immutable Git tree')
    tokens = {name.rsplit('.', 1)[1] for name in renames}
    if not all(token.isidentifier() for token in tokens):
        raise ProjectionError('Unsupported inline name')
    with timed('xml.search'):
        matches = source.git.execute('grep', '-a', '-F', '-l', '-z', '-f', '-', source.tree, '--', '*.xml',
                                     input=('\n'.join(sorted(tokens))+'\n').encode(), allowed=(0, 1))
    if matches.stderr or bool(matches.stdout) != (matches.returncode == 0):
        raise ProjectionError('Cannot establish inline name usage')
    paths = {hit.removeprefix(source.tree + ':') for hit in matches.stdout.decode().split('\0') if hit}
    selected = {}
    for path in sorted(paths - changed.keys() - deleted):
        if not xml_compare.is_role_rights_file(path):
            raise ProjectionError('Unverified dependency on renamed member: ' + path)
        row = data['files'][path]
        owners = row['owner_ids']
        if len(owners) != 1:
            raise ProjectionError('Ambiguous role owner: ' + path)
        key = owners[0] + partial_role_rights.RIGHTS_STREAM
        entry = data['entries'].get(key, {})
        if (entry.get('outputs') != [path] or entry.get('owner_id') != owners[0]
                or entry.get('status') != 'supported' or old(key)[1] != new(key)[1]):
            raise ProjectionError('Unverified role stream: ' + path)
        selected[path] = row
    result = {}
    selectors = sorted(renames.keys() | set(renames.values()))

    def project_role(path, raw):
        with timed('xml.selectors'):
            result[path] = partial_role_rights.project_selectors(raw, renames, tokens)
        if proofs is not None:
            proofs[path] = (selected[path]['sha256'], digest(result[path]), selectors)

    source.read_files(selected, project_role)
    return result


def project(data, state, previous, old, new, keys, config, source, added, removed, parents, *, compiler_factory):
    root = data['root_id']
    current = state['objects']
    if not parents <= keys:
        raise ProjectionError('Changed object lacks its owner registration')
    compact = root in parents and any(sum(r['parent_id']==root for r in side.values()) + 1
                                      > limits.get('read_context_bodies') for side in (previous,current))
    if compact:
        def stripped(read):
            return native_collections.project_root_members(read(root)[1],root,state['platform'],set())
        if stripped(old) != stripped(new):
            raise ProjectionError('Root properties changed alongside large collections')
        keys = keys - {root}
    plans = {}
    for oid in parents:
        definition = data['objects'][oid]['definition']
        if not definition:
            raise ProjectionError('Cannot verify registration of an opaque parent')
        kind = definition['kind']
        plans[oid] = inventory.registrations(oid,kind,old(oid)[1],new(oid)[1],previous,current,
                                             state['platform'], compact_root=compact and oid == root)
    paths = selected_outputs(data, keys | removed)
    deleted = {name for name,k in paths.items() if k in removed}
    if added or removed:
        other = dict(objects=current,root_id=root,entries={k:dict(owner_id=oid)
                     for oid,obj in current.items() for k in (oid,*obj['externals']) if k in added or k in keys})
        bodies = context(data, keys | removed, old, old) | context(other, keys | added, new, new)
    else:
        bodies = context(data,keys,old,new)
    bodies |= providers(data,paths,source)
    if max(len(bodies & side.keys()) for side in (previous,current)) > limits.get('read_context_bodies'):
        raise ProjectionError('Fragment exceeds read_context_bodies')
    executable = config['ibcmd']
    ibcmd_runtime.require(executable)
    options = dict(compiler=dict(backend='ibcmd', executable=executable),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    target = {}
    with compiler_factory(options, base_free=True) as driver:
        def export(read, records, selection, result):
            if not selection:
                return {}
            with TemporaryDirectory(dir=driver.work) as work:
                return export_fragment(driver,Path(work),data,state,read,records,
                                       bodies & records.keys(),selection,result=result)
        with timed('xml.export_before'):
            before = export(old,previous,keys | removed,{})
        for name in paths:
            if digest(before[name]) != data['files'][name]['sha256']:
                raise ProjectionError('Scoped export does not reproduce the frozen file: ' + name)
        with timed('xml.export_after'):
            after = export(new,current,keys | added,target)
    definitions = dict(data['objects'])
    for oid in added & current.keys():
        definitions[oid] = target['objects'][oid]
    changed = {name:raw for name,raw in after.items() if before.get(name)!=raw}
    renames = {}
    for name,key in paths.items():
        if name not in changed or key not in previous or name!=data['objects'][key]['definition']['path']:
            continue
        prior = partial.metadata_xml(before[name],key)
        actual = partial.metadata_xml(after[name],key)
        for kind,(a,b) in plans.get(key,{}).items():
            inventory.verify_registration(prior,kind,inventory.names(data['objects'],kind,a))
            inventory.verify_registration(actual,kind,inventory.names(definitions,kind,b))
            for node in (prior,actual):
                children = node.find(partial.Q+'ChildObjects')
                if children is not None:
                    for child in children.findall(partial.Q+kind):
                        children.remove(child)
        if compiled_metadata.topology(prior) != compiled_metadata.topology(actual):
            renames.update(inline_renames(data, key, prior, actual))
    if renames:
        with timed('xml.dependencies'):
            changed.update(dependent_files(data, source, renames, changed, deleted, old, new,
                                           config.get('role_projections')))
    if {paths[n] for n in changed if n in paths} != keys:
        raise ProjectionError('Changed native records have no observable file delta')
    if compact:
        name, raw = inventory.root_xml(source,data,definitions,plans[root])
        changed[name] = raw
    if added or removed:
        inventory.verify_subtrees(previous,removed,old,data['objects'],before,state['platform'])
        inventory.verify_subtrees(current,added,new,definitions,after,state['platform'])
        dump = 'ConfigDumpInfo.xml'
        if dump in data['files']:
            original = frozen_bytes(source,dump,data['files'][dump])
            changed[dump] = inventory.update_dump(original,target.get('dump'),added,removed)
        inventory.merge(data,target,added,removed,deleted,current)
    return changed
