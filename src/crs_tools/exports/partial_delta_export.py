"""Prove a local XML delta from verified records or paired CF fragments."""
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError
from crs_tools.workspace.timing import stage as timed

from crs_tools.formats import cf_records, schema_content
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.compiler import ibcmd_runtime
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.exports import historical_types, export_coverage, partial_baseline as partial, partial_rows
from crs_tools.changes import compiled_metadata, partial_role_rights as rights
from crs_tools.changes.partial_cf import (
    ProjectionError, context, context_groups, dependency_context, fragment_image, provider_ids,
    provider_paths, xml_providers,
)
from crs_tools.metadata import metadata_identifiers, native_collections, native_streams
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


def _existing_rights(data, keys):
    for key in keys:
        entry = data['entries'][key]
        oid = entry['owner_id']
        definition = data['objects'][oid]['definition']
        if (not definition or definition['kind'] != 'Role' or key != oid + rights.RIGHTS_STREAM
                or entry['outputs'] != ['Roles/' + definition['name'] + rights.RIGHTS_SUFFIX]):
            return False
    return bool(keys)


def _pinned_rights(data, prior, state, old, new, paths, keys):
    """Use the verified XML/native pair only when target grants can be counted independently."""

    pinned = {}
    for path, key in paths.items():
        if not path.endswith(rights.RIGHTS_SUFFIX) or not _existing_rights(data, {key}):
            continue
        oid = data['entries'][key]['owner_id']
        if oid in keys or prior['entries'][oid] != state['entries'][oid]:
            continue
        raw = new(key)[1]
        if digest(raw) != state['entries'][key] or digest(old(key)[1]) != prior['entries'][key]:
            raise ProjectionError('Role rights differ from native index: ' + path)
        expected = rights.direct_targets(data, raw, keys)
        if expected:
            pinned[key] = expected
    return pinned


def _fragment_keys(data, versions, bodies, keys):
    # Names of predefined values come from separate records. The compiler needs
    # these in context, but their outputs are not part of the selected delta.
    context_keys = {key for oid in bodies for key in versions[oid]['externals']
                    if key not in keys and key in data['entries']
                    and any(p.endswith('/Ext/Predefined.xml') for p in data['entries'][key]['outputs'])}
    return keys | context_keys


def _record(data, key):
    owner = data['entries'].get(key, {}).get('owner_id') or key.partition('.')[0]
    definition = data['objects'].get(owner, {}).get('definition') or {}
    return f"{definition.get('path', owner)} [{key}]"


def _companion_delta(data, transitions, old, new, before, after):
    """Prove both sides before changing the frozen inventory or accepting a deletion."""
    incoming, outgoing = {}, set()
    occupied = {name.casefold() for name in data['files']} if transitions else set()
    for key, outputs in transitions.items():
        entry = data['entries'][key]
        oid = entry['owner_id']
        definition = data['objects'][oid]['definition']
        route = native_streams.routes(definition['kind']).get(key[len(oid):])
        if not route or not key.startswith(oid + '.'):
            raise ProjectionError('Invalid compound stream owner: ' + _record(data, key))
        for side, read, names, files in (('before', old, entry['outputs'], before),
                                        ('after', new, outputs, after)):
            try:
                export_coverage.verify_compound_outputs(
                    definition, route, read(key)[1], {p: files[p] for p in names})
            except (ValueError, KeyError, IndexError, TypeError, ParseError) as exc:
                raise ProjectionError(f'Unverified {side} {route["codec"]} companion files: '
                                      + _record(data, key)) from exc
        outgoing.update(set(entry['outputs']) - outputs.keys())
        for name in outputs.keys() - set(entry['outputs']):
            if name.casefold() in occupied:
                raise ProjectionError('Conflicting companion path: ' + _record(data, key) + ' ' + name)
            occupied.add(name.casefold())
            incoming[name] = key
    return incoming, outgoing


def export_fragment(driver, folder, data, state, read, versions, bodies, keys, *, result=None, transitions=None, side=None):
    """No full CF is passed to the compiler, including when a local export fails."""
    fragment = folder / 'selection.cf'
    target = folder / 'xml'
    selected = _fragment_keys(data, versions, bodies, keys)
    budget = limits.ContextBudget(folder)
    budget.check_index(state, bodies | selected)
    image, objects = fragment_image(read, versions, bodies, selected, budget=budget)
    cf_records.write_cf(fragment, image, file_backed=True)
    del image
    from crs_tools.exports import export_checkpoint
    fragment_state = dict(state, objects=objects, cf_sha256=limits.file_digest(fragment))
    missing_root = False
    try:
        report, target, index = export_checkpoint.configuration(
            driver, fragment, target, fragment_state, [side, sorted(keys), sorted(bodies), sorted(selected)],
            fragment=state['root_id'] not in keys)
    except CompilationRejected as error:
        # Only a context root may be opaque. The caller verifies any separately
        # projected root registration and compares the source files before publication.
        root = state['root_id']
        if (error.codes != {'missing_root_descriptor'} or not keys or root in keys
                or not keys.isdisjoint(versions[root]['externals'])):
            raise
        report = error.report
        target = getattr(error, 'checkpoint_output', target)
        index = None
        missing_root = True
    view = partial.coverage(fragment_state, fragment, target, report, missing_root=missing_root, verified_index=index)
    for key in keys:
        row = view['entries'][key]
        if key not in data['entries']:
            if row['owner_id'] not in versions or row['status'] != 'supported':
                raise ProjectionError('New record missing from compiler coverage: ' + key)
            continue
        expected = data['entries'][key]
        oid = expected['owner_id']
        definition = data['objects'][oid]['definition']
        if (row['status'] != 'supported' or row['owner_id'] != oid
                or view['objects'][oid]['definition'] != definition):
            raise ProjectionError('Scoped export changed identity or coverage: ' + _record(data, key))
        if len(set(row['outputs'])) != len(row['outputs']):
            raise ProjectionError('Duplicate scoped output: ' + _record(data, key))
        if set(row['outputs']) != set(expected['outputs']):
            if transitions is None:
                raise ProjectionError('Scoped export changed frozen paths: ' + _record(data, key))
            if key == oid or any(p not in view['files'] for p in row['outputs']):
                raise ProjectionError('Unsupported change of output paths: ' + _record(data, key))
            transitions[key] = {p: view['files'][p] for p in row['outputs']}
    if result is not None:
        result.update(view)
        if 'ConfigDumpInfo.xml' in view['files']:
            result['dump'] = frozen_bytes(target,'ConfigDumpInfo.xml',view['files']['ConfigDumpInfo.xml'])
    paths = selected_outputs(view, keys)
    return {name: frozen_bytes(target, name, view['files'][name]) for name in paths}


def providers(data, paths, source, *, read=None, platform=None):
    """Generated type IDs are not object IDs. Resolve names in proven source XML."""
    return xml_providers(data, (frozen_bytes(source,path,data['files'][path]) for path in paths
                                if path.endswith('.xml') and path != 'Configuration.xml'),
                         read=read, platform=platform)


def inline_renames(data, key, prior, actual, *, old=None, new=None, records=None):
    """Match only surviving inline UUIDs. Stored registrations are checked separately."""
    from crs_tools.metadata.compiled_graph import named_features
    from crs_tools.changes.native_owner_paths import stored_qualified_name
    diff = compiled_metadata.inline_changes(prior, actual)
    if diff['added'] and not diff['removed'] and not diff['renamed'] and old and new and records is not None:
        inventory.verify_inline_additions(key, diff['added'], compiled_metadata.topology(actual)[0],
                                          old, new, records)
        return {}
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


def _git_xml_matches(source, tokens, *, declarations=False, ignore_case=False, pattern='*.xml'):
    # External resources cannot declare a generated type. Search only the pinned tree.
    options = ('-i',) if declarations or ignore_case else ()
    exclude = (':(exclude,glob)**/Ext/*',) if declarations else ()
    with timed('xml.search'):
        matches = source.git.execute('grep', '-a', '-F', '-l', '-z', *options, '-f', '-', source.tree,
                                     '--', pattern, *exclude,
                                     input=('\n'.join(sorted(tokens))+'\n').encode(), allowed=(0, 1))
    if matches.stderr or bool(matches.stdout) != (matches.returncode == 0):
        raise ProjectionError('Cannot establish XML reference usage')
    return {hit.removeprefix(source.tree + ':') for hit in matches.stdout.decode().split('\0') if hit}


def _schema_types(selection, records, read):
    """Inspect only selected template streams, never companions of other objects."""
    wanted = set()
    classes = metadata_identifiers.class_labels()
    for key in selection:
        oid, dot, suffix = key.partition('.')
        if not dot or oid not in records:
            continue
        kind = classes.get(records[oid]['class_id'])
        if kind not in ('Template', 'CommonTemplate'):
            continue
        if native_streams.routes(kind).get(dot + suffix, {}).get('codec') != 'Template':
            continue
        code = native_streams.template_content_code(kind, read(oid)[1])
        if native_streams.TEMPLATE_TYPES.get(code) == 'DataCompositionSchema':
            wanted.update(schema_content.type_ids(read(key)[1]))
    return wanted


def _read_sources(data, paths, source, add):
    from crs_tools.workspace import git_baseline

    files = {path: data['files'][path] for path in paths}
    if isinstance(source, git_baseline.Tree):
        source.read_files(files, add)
    else:
        for path, row in files.items():
            add(path, frozen_bytes(source, path, row))


def _read_types(data, source, paths=None):
    declarations = {}
    for oid, row in data['objects'].items():
        definition = row['definition']
        if not definition or (paths is not None and definition['path'] not in paths):
            continue
        path = definition['path']
        if path in declarations:
            raise ProjectionError('Ambiguous type declaration: ' + path)
        declarations[path] = oid
    index = {}

    def consume(path, raw):
        if b'GeneratedType' in raw:
            oid = declarations[path]
            partial.register_types(index, oid, partial.type_ids(partial.metadata_xml(raw, oid)))

    _read_sources(data, declarations, source, consume)
    return index


def rebuild_types(data, source):
    """Upgrade an older coverage snapshot once, using its verified XML."""
    data.update(type_owners=_read_types(data, source), type_scope=partial.type_scope(data))


def update_types(data, changes):
    """Replace only changed declarations. Never edit a previous snapshot's owner lists."""
    objects = data['objects']
    updated = {oid: row['definition']['path'] for oid, row in objects.items()
               if row['definition'] and row['definition']['path'] in changes}
    values = {}
    for oid, path in updated.items():
        raw = changes[path]
        if digest(raw) != data['files'][path]['sha256']:
            raise ProjectionError('Changed type declaration checksum: ' + path)
        values[oid] = partial.type_ids(partial.metadata_xml(raw, oid))
    data.update(type_owners=partial.replace_types(data['type_owners'], objects, values),
                type_scope=partial.type_scope(data))


def _type_owners(data, source, wanted):
    """Only a verified GeneratedType declaration can establish TypeId ownership."""
    if not wanted:
        return {}
    from crs_tools.workspace import git_baseline

    index = data.get('type_owners')
    if (index is None or data.get('type_scope') != partial.type_scope(data)
            or any(not index.get(value) or any(not data['objects'].get(oid, {}).get('definition')
                                               for oid in index[value]) for value in wanted)):
        paths = _git_xml_matches(source, wanted, declarations=True) if isinstance(source, git_baseline.Tree) else None
        index = _read_types(data, source, paths)
    return partial.unique_type_owners(index, wanted, error=ProjectionError)


def dependent_files(data, source, renames, changed, deleted, old, new, proofs=None):
    from crs_tools.workspace import git_baseline
    from crs_tools.changes import xml_compare
    if not isinstance(source, git_baseline.Tree):
        raise ProjectionError('Inline rename requires an immutable Git tree')
    tokens = {name.rsplit('.', 1)[1] for name in renames}
    if not all(token.isidentifier() for token in tokens):
        raise ProjectionError('Unsupported inline name')
    paths = _git_xml_matches(source, tokens)
    selected = {}
    for path in sorted(paths - changed.keys() - deleted):
        if not xml_compare.is_role_rights_file(path):
            raise ProjectionError('Unverified dependency on renamed member: ' + path)
        row = data['files'][path]
        owners = row['owner_ids']
        if len(owners) != 1:
            raise ProjectionError('Ambiguous role owner: ' + path)
        key = owners[0] + rights.RIGHTS_STREAM
        entry = data['entries'].get(key, {})
        if (entry.get('outputs') != [path] or entry.get('owner_id') != owners[0]
                or entry.get('status') != 'supported' or old(key)[1] != new(key)[1]):
            raise ProjectionError('Unverified role stream: ' + path)
        selected[path] = row
    result = {}
    selectors = sorted(renames.keys() | set(renames.values()))

    def project_role(path, raw):
        with timed('xml.selectors'):
            result[path] = rights.project_selectors(raw, renames, tokens)
        if proofs is not None:
            proofs[path] = (selected[path]['sha256'], digest(result[path]), selectors)

    source.read_files(selected, project_role)
    return result


def _role_providers(data, paths, source):
    """Read each frozen file once, including inline targets such as WebService operations."""
    references = {}

    def add(path, raw):
        references[paths[path]] = provider_paths(raw)

    _read_sources(data, paths, source, add)
    resolved = provider_ids(data, set().union(*references.values()))
    return {key: {resolved[p] for p in refs if p in resolved} for key, refs in references.items()}


def _projection_groups(data, state, previous, old, new, keys, paths, source, added, removed, parents, *, budget=None, pinned=frozenset(), links=None, type_transition=None):
    root, current = data['root_id'], state['objects']
    if pinned:
        paths = {p: k for p, k in paths.items() if k not in pinned}

    def dependencies(selection):
        # Only the target is compiled for independently verified direct grants.
        def scope(keys, read):
            groups = links.groups(keys) if links else None
            return context(data, keys, read, new, groups=groups)

        paired = scope(selection - pinned, old)
        direct = selection & pinned
        return paired | scope(direct, new) if direct else paired

    if not (added or removed or parents) and _existing_rights(data, keys):
        targets = _role_providers(data, paths, source)

        def resolve(selection):
            ids = set().union(*(targets[k] for k in selection - pinned))
            # Only external rights changed. The declarations of all providers are stable.
            return dependency_context(current, root, dependencies(selection) | ids, new, state['platform'])

        budget = budget or limits.ContextBudget()

        def check(selection, bodies):
            budget.require(0, len(bodies))
            budget.check_index(state, bodies | _fragment_keys(data, current, bodies, selection))

        return [(selection, bodies, bodies) for selection, bodies in context_groups(keys, resolve, check)]

    if added or removed:
        links = links or inventory.dependencies(previous, current, root)
        bodies = context(data, keys | removed, old, old, groups=links.groups(keys | removed, previous=True))
        bodies |= context(dict(objects=current, root_id=root), keys | added, new, new,
                          groups=links.groups(keys | added))
    else:
        bodies = dependencies(keys)
    bodies |= providers(data,paths,source,read=old,platform=state['platform'])
    before = _schema_types(keys | removed, previous, old)
    after = before if old is new and not (added or removed) else _schema_types(keys | added, current, new)
    # Older snapshots pay for an initial scan only when a schema actually needs it.
    if (before or after) and 'type_owners' not in data and data.get('cache_index_sha256'):
        with timed('coverage.type_owners'):
            rebuild_types(data, source)
    if type_transition and (before or after):
        # Both exports still have to reproduce the pinned source and pass their own coverage checks.
        from crs_tools.metadata import metadata_type_sets
        previous_view, selected_view, _ = type_transition
        if (previous is not previous_view.state['objects'] or current is not selected_view.state['objects']
                or old != previous_view.fragment_record or new != selected_view.fragment_record):
            raise ValueError('Foreign native readers in historical projection')
        platform_types = set(metadata_type_sets.profile().values())
        try:
            left, right = historical_types.resolve(data, source, *type_transition,
                                                   before-platform_types, after-platform_types)
        except historical_types.Unavailable as exc:
            raise ProjectionError(str(exc)) from exc
        original = {item.owner for item in left.values()}
        target = {item.owner for item in right.values()}
    else:
        owners = _type_owners(data, source, before | after)
        original = {owners[value] for value in before}
        target = {owners[value] for value in after}
        if old is not new:
            for oid in target:
                if oid not in current or oid not in previous or old(oid)[1] != new(oid)[1]:
                    raise ProjectionError('Cannot prove target schema type owner: ' + oid)

    def closed(records, read, selection, required):
        if not selection:
            return set()
        return dependency_context(records, root, bodies & records.keys(), read, state['platform'],
                                  required=required)

    return [(keys, closed(previous, old, keys | removed, original), closed(current, new, keys | added, target))]


def _dependent_outputs(keys, data, state, previous, old, new, source, structure, options, factory, type_transition):
    """Prove the old rendering before accepting a new interpretation of the same stream."""
    paths = selected_outputs(data, keys)
    with factory(options, base_free=True) as driver:
        groups = _projection_groups(data, state, previous, old, new, keys, paths, source,
                                    set(), set(), structure.parents, links=structure.links, type_transition=type_transition,
                                    budget=limits.ContextBudget(driver.work))
        outputs = {}
        for group, left, right in groups:
            for records, reader, bodies, coverage in (
                    (previous, old, left, data), (state['objects'], new, right, structure.target)):
                with TemporaryDirectory(dir=driver.work) as work:
                    files = export_fragment(driver, Path(work), coverage, state, reader,
                                            records, bodies, group, side='before' if reader is old else 'after')
                if reader is old:
                    for path, raw in files.items():
                        if digest(raw) != data['files'][path]['sha256']:
                            raise ProjectionError('Dependent source cannot be reproduced: '+path)
                else:
                    outputs.update(files)
        return outputs


def compact_collections(root, previous, current):
    return any(sum(r['parent_id'] == root for r in side.values()) + 1 > limits.get('read_context_bodies')
               for side in (previous, current))


def verify_root_properties(root, platform, before, after, *, historical):
    left = native_collections.project_root_members(before, root, platform, set())
    right = native_collections.project_root_members(after, root, platform, set())
    if left != right and not (historical and native_collections.same_root_xml(left, right, root, platform)):
        raise ProjectionError('Root properties changed alongside large collections')


def project(data, state, previous, old, new, keys, config, source, added, removed, parents, *,
            compiler_factory, prior=None, links=None, structure=None, historical=False, type_transition=None, target_coverage=None):
    root = data['root_id']
    current = state['objects']
    if not parents <= keys:
        raise ProjectionError('Changed object lacks its owner registration')
    plans = structure.plans if structure else {}
    if structure:
        structure.require_projectable(historical=historical)
        if not structure.replacement:
            structure = None
    if structure:
        parents = structure.parents.keys() - structure.added.keys()
        keys = keys | structure.moving | parents
    if historical and structure and removed:
        # The predecessor tree, native registration delta and all outgoing
        # producers were proved in structural_delta.plan. Never reconstruct
        # deleted legacy declarations from an incomplete compiler context.
        if (removed != structure.removed or structure.discarded != selected_outputs(data,removed).keys()
                or not removed.isdisjoint(keys)):
            raise ProjectionError('Historical deletion differs from the verified subtree')
        removed = set()
    projected_root = structure.root_projection if historical and structure else None
    compact = root in keys and (projected_root is not None or compact_collections(root, previous, current))
    if compact:
        if projected_root is None:
            verify_root_properties(root, state['platform'], old(root)[1], new(root)[1], historical=historical)
        # A permutation changes the registration but adds or removes no children.
        parents = parents | {root}
        keys = keys - {root}
    for oid in parents - plans.keys():
        definition = data['objects'][oid]['definition']
        if not definition:
            raise ProjectionError('Cannot verify registration of an opaque parent')
        kind = definition['kind']
        plans[oid] = inventory.registrations(oid,kind,old(oid)[1],new(oid)[1],previous,current,
                                             state['platform'], compact_root=compact and oid == root)
    if compact and not (keys or added or removed):
        definitions = structure.target['objects'] if structure else data['objects']
        name, raw = inventory.root_xml(source, data, definitions, plans[root], read_before=old, read_after=new)
        return {name: raw}
    paths = selected_outputs(data, keys | removed)
    pinned = {}
    if prior and not (added or removed) and data.get('cache_index_sha256'):
        pinned = _pinned_rights(data, prior, state, old, new, paths, keys)
    # Only the compiler's input copy may change. Plan dependencies against the original records.
    equivalent = {}
    for oid in keys & previous.keys():
        projected = inventory.equivalent_body(oid, data['objects'][oid], old, new)
        if projected is not None:
            equivalent[oid] = projected

    def compiler_source(key):
        return (None, equivalent[key]) if key in equivalent else old(key)

    deleted = {name for name,k in paths.items() if k in removed}
    executable = config['ibcmd']
    version = ibcmd_runtime.require(executable)
    options = dict(compiler=dict(backend='ibcmd', executable=executable),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    target = {} if target_coverage is None else target_coverage
    with compiler_factory(options, base_free=True) as driver:
        budget = limits.ContextBudget(driver.work)

        def plan(selection, selected_paths):
            return _projection_groups(data, state, previous, old, new, selection, selected_paths, source,
                                      added, removed, parents, budget=budget, pinned=pinned.keys(), links=links,
                                      type_transition=type_transition)

        groups = plan(keys, paths)
        pair = None
        if (prior and not pinned and not equivalent and version == ibcmd_runtime.SUPPORTED_PREVIEW and len(groups) == 1
                and not (added or removed or parents or compact)):
            _, left, right = groups[0]
            if left == right:
                with timed('xml.export_rows'):
                    pair = partial_rows.project(driver, data, source, prior, state, old, new,
                                                right, _fragment_keys(data, current, right, keys), paths)

        active = None
        transitions = {}

        def export(read, records, extra, side, result=None):
            nonlocal active
            outputs = {}
            for active, (group, left, right) in enumerate(groups):
                selection = group | extra
                if side == 'before':
                    selection = selection - pinned.keys()
                if not selection:
                    continue
                with TemporaryDirectory(dir=driver.work) as work:
                    try:
                        coverage = structure.target if structure and side == 'after' else data
                        files = export_fragment(driver, Path(work), coverage, state, read, records,
                                                left if side == 'before' else right, selection, result=result, side=side,
                                                transitions=transitions if side == 'after' and not structure else None)
                    except limits.ContextCapacityExceeded:
                        raise
                    except ProjectionError as exc:
                        raise ProjectionError(f'XML export {side}: {exc}') from exc
                    except (ValueError, KeyError, ParseError) as exc:
                        if 'Insufficient disk space' in str(exc):
                            raise
                        group_label = (_record(data, next(iter(selection))) if len(selection) == 1
                                       else f'{len(selection)} selected records')
                        reason = ('compiler rejected the fragment' if isinstance(exc, CompilationRejected)
                                  else 'cannot verify fragment or export coverage')
                        raise ProjectionError(f'XML export {side}: {reason}: {group_label}') from exc
                if not outputs.keys().isdisjoint(files):
                    raise ProjectionError('Overlapping scoped export outputs')
                outputs.update(files)
            return outputs

        while pair is None:
            try:
                with timed('xml.export_before'):
                    before = export(compiler_source if equivalent else old, previous, removed, 'before')
                for name, key in paths.items():
                    if key in pinned:
                        before[name] = frozen_bytes(source, name, data['files'][name])
                    elif digest(before[name]) != data['files'][name]['sha256']:
                        raise ProjectionError('Scoped export does not reproduce the frozen file: ' +
                                              name + ' ' + _record(data, key))
                with timed('xml.export_after'):
                    transitions.clear()
                    after = export(new, current, added, 'after', target if added or removed else None)
                pair = before, after
            except limits.ContextCapacityExceeded:
                # The decoded size can exceed the estimate. Recheck both sides with identical groups.
                if added or removed or parents or not _existing_rights(data, keys):
                    raise
                group = groups[active][0]
                if len(group) < 2:
                    raise
                ordered = sorted(group)
                mid = len(ordered) // 2
                replacement = []
                for part in (set(ordered[:mid]), set(ordered[mid:])):
                    replacement.extend(plan(part, {p: k for p, k in paths.items() if k in part}))
                groups[active:active + 1] = replacement
    before, after = pair
    incoming, outgoing = _companion_delta(data, transitions, old, new, before, after)
    paths.update(incoming)
    deleted.update(outgoing)
    for name, key in paths.items():
        if key in pinned:
            rights.verify_direct_export(name, after[name], pinned[key])
    definitions = dict(structure.target['objects'] if structure else data['objects'])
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
            inventory.verify_registration(prior,kind,inventory.names(data['objects'],kind,a,parent=key,read=old))
            inventory.verify_registration(actual,kind,inventory.names(definitions,kind,b,parent=key,read=new))
            for node in (prior,actual):
                children = node.find(partial.Q+'ChildObjects')
                if children is not None:
                    for child in children.findall(partial.Q+kind):
                        children.remove(child)
        if compiled_metadata.topology(prior) != compiled_metadata.topology(actual):
            renames.update(inline_renames(data, key, prior, actual, old=old, new=new, records=current))
    if renames:
        with timed('xml.dependencies'):
            changed.update(dependent_files(data, source, renames, changed, deleted, old, new,
                                           config.get('role_projections')))
    observed = {paths[n] for n in changed.keys() | outgoing if n in paths}
    if structure:
        observed.update(structure.moving)
    mismatch = observed ^ (keys - equivalent.keys())
    if mismatch:
        key = min(mismatch)
        reason = ('Equivalent native record changed its XML' if key in equivalent else
                  'Changed native records have no observable file delta')
        raise ProjectionError(reason + ': ' + _record(data, key))
    if compact:
        name, raw = projected_root or inventory.root_xml(
            source, data, definitions, plans[root], read_before=old, read_after=new)
        changed[name] = raw
    if structure:
        structure.verify(changed)
        inventory.verify_subtrees(current, structure.moving | structure.added.keys(), new, definitions, after, state['platform'])
        if structure.dependents:
            def export_pending(pending):
                return _dependent_outputs(pending, data, state, previous, old, new, source,
                                          structure, options, compiler_factory, type_transition)
            changed.update(structure.dependents.apply(
                structure.target, changed, state['platform'], export_pending))
        return changed
    if added or removed:
        inventory.verify_subtrees(previous,removed,old,data['objects'],before,state['platform'])
        inventory.verify_subtrees(current,added,new,definitions,after,state['platform'])
        if historical:
            # revision_blocks owns the historical inventory. Keep the prior bindings immutable.
            return changed
        dump = 'ConfigDumpInfo.xml'
        if dump in data['files']:
            original = frozen_bytes(source,dump,data['files'][dump])
            changed[dump] = inventory.update_dump(original,target.get('dump'),added,removed)
        inventory.merge(data,target,added,removed,deleted,current)
    else:
        for name in outgoing:
            del data['files'][name]
    for key, outputs in transitions.items():
        data['entries'][key]['outputs'] = list(outputs)
    for name, key in incoming.items():
        data['files'][name] = transitions[key][name]
    return changed
