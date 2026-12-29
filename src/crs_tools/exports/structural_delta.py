"""Plan a CF transition from two adjacent native states and the older XML bindings."""
from dataclasses import dataclass, field
from time import perf_counter
from xml.etree import ElementTree as ET

from crs_tools.changes import declaration_name_projection, partial_subsystem_content as content
from crs_tools.changes import native_owner_paths, partial_delta_inventory as inventory
from crs_tools.compiler.export_xml import metadata_xml
from crs_tools.repository import repository_metadata
from crs_tools.exports import historical_subsystem, historical_types
from crs_tools.exports import partial_delta_export as scoped, object_rows, rename_dependencies
from crs_tools.formats.xml_qnames import DUMP_INFO as D, MD
from crs_tools.metadata import compiled_graph, native_streams
from crs_tools.storage.frozen_inputs import frozen_bytes


def _label(objects, oid):
    row = objects[oid]
    definition = row['definition']
    name = definition['kind'] + '.' + definition['name']
    parent = row['parent_id']
    if parent in objects and objects[parent]['definition']['kind'] != 'Configuration':
        return _label(objects, parent) + '.' + name
    return name


def _declaration(objects, oid, raw):
    definition = objects[oid]['definition']
    node = metadata_xml(raw, oid)
    if (node.tag != MD + definition['kind'] or
            node.findtext(MD+'Properties/'+MD+'Name') != definition['name']):
        raise ValueError('Unverified structural declaration: '+oid)
    return node


@dataclass(frozen=True)
class Snapshot:
    state: dict
    read: object

    def __call__(self, key):
        return self.read(key)


@dataclass
class ModuleDelta:
    """One canonical path per external module on a surviving owner."""
    incoming: dict = field(default_factory=dict)
    outgoing: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)

    def __bool__(self):
        return bool(self.incoming or self.outgoing)

    def verify(self, outputs):
        if (set(self.incoming.values()) != self.outputs.keys()
                or any(outputs.get(path) != raw for path, raw in self.outputs.items())
                or any(path in outputs for path in self.outgoing.values())):
            raise ValueError('Historical module paths or bytes differ from native records')


def stream_owners(data, source, old, new, owners, streams):
    """Bind retained declarations to both native registrations and to the preceding tree."""
    left = historical_types.registered(old, owners)
    right = historical_types.registered(new, owners)
    claims = scoped.selected_outputs(data, owners | streams)
    for oid in owners:
        owner = data['objects'][oid]
        definition = owner['definition']
        if not definition:
            raise ValueError('Missing covered owner declaration')
        path = definition['path']
        if (left.get(oid) != right.get(oid) or left.get(oid) != (
                definition['kind'], definition['name'], path)
                or claims.get(path) != oid or data['entries'][oid]['owner_id'] != oid
                or data['entries'][oid]['outputs'] != [path]):
            raise ValueError('Unverified external stream registration: '+oid)
        _declaration(data['objects'], oid, frozen_bytes(source, path, data['files'][path]))
    return claims


def modules(data, source, old, new, links, projector):
    """Prove both presence and absence from the complete native graphs, not sparse XML."""
    result = ModuleDelta()
    previous, current = old.state['objects'], new.state['objects']
    added = {k for k in links.after.keys()-links.before.keys() if links.after[k] in previous}
    removed = {k for k in links.before.keys()-links.after.keys() if links.before[k] in current}
    if not added and not removed:
        return result
    owners = {links.after[k] for k in added} | {links.before[k] for k in removed}
    root = old.state['root_id']
    if root in owners:
        raise ValueError('Unverified external module owner')
    claims = stream_owners(data, source, old, new, owners, removed)
    for oid in owners:
        owner = data['objects'][oid]
        if (data['entries'][oid]['version'] != previous[oid]['local']
                or set(owner['entries']) != {oid, *previous[oid]['externals']}
                or any(owner[k] != previous[oid][k] or owner[k] != current[oid][k]
                       for k in ('class_id','parent_id'))):
            raise ValueError('Unverified external module registration: '+oid)
    occupied = {p.casefold() for p in data['files']}
    for key in sorted(added | removed):
        incoming = key in added
        view, absent = (new, old) if incoming else (old, new)
        oid = (links.after if incoming else links.before)[key]
        item = view.state['objects'][oid]
        definition = data['objects'][oid]['definition']
        rule = native_streams.routes(definition['kind']).get(key[len(oid):])
        if (not key.startswith(oid+'.') or not rule or rule['codec'] != 'Module'
                or not item['externals'].get(key) or key in absent.state['entries']
                or key in absent.state['objects'][oid]['externals']):
            raise ValueError('Unsupported external module transition: '+key)
        path = native_streams.export_path(definition, rule)
        original = None
        if incoming:
            if key in data['entries'] or path.casefold() in occupied:
                raise ValueError('Conflicting incoming module path: '+path)
            occupied.add(path.casefold())
            result.incoming[key] = path
        else:
            entry = data['entries'][key]
            if (claims.get(path) != key or entry['outputs'] != [path]
                    or entry['version'] != item['externals'][key]):
                raise ValueError('Unverified removed module binding: '+path)
            original = frozen_bytes(source, path, data['files'][path])
            result.outgoing[key] = path
        raw = historical_types.body_bytes(view, key)
        projected = projector(oid, item['class_id'], key, path, original, None, raw)
        if not projected or not projected.decode('utf-8-sig') or (not incoming and projected != original):
            raise ValueError('Unverified external module content: '+path)
        if incoming:
            result.outputs[path] = projected
    return result


@dataclass
class Transition:
    target: dict
    removed: set
    moving: set
    paths: dict
    parents: dict
    labels: dict
    plans: dict
    links: inventory.Dependencies
    added: dict
    renamed: dict
    changed: set
    discarded: frozenset
    dependents: rename_dependencies.Dependents = None
    subsystem_outputs: dict = field(default_factory=dict)
    root_projection: tuple[str, bytes] | None = None
    modules: ModuleDelta = field(default_factory=ModuleDelta)
    former_names: frozenset = frozenset()

    @property
    def replacement(self):
        return bool(self.removed or self.moving)

    def require_projectable(self, *, historical=False):
        incoming = self.links.after.keys() - self.links.before.keys()
        if historical and (not self.moving or incoming):
            if self.moving and (not self.renamed or not self.added or self.removed or self.modules
                    or self.discarded or not self.moving.isdisjoint(incoming)
                    or any(self.links.before.get(k) != self.links.after[k] for k in self.moving)
                    or any(self.target['objects'][oid]['parent_id'] in self.moving for oid in self.added)):
                raise ValueError('Unverified mixed historical move')
            if {k for k in incoming if self.links.after[k] not in self.added} != self.modules.incoming.keys():
                raise ValueError('Unverified mixed historical membership')
            outgoing = self.links.before.keys() - self.links.after.keys()
            surviving = {k for k in outgoing if self.links.before[k] in self.target['objects']}
            if (outgoing != self.removed or surviving != self.modules.outgoing.keys()
                    or not set(self.modules.outgoing.values()) <= self.discarded
                    or not self.added.keys() <= incoming or not self.discarded.isdisjoint(self.subsystem_outputs)):
                raise ValueError('Unverified mixed historical membership')
            return
        if self.replacement and incoming:
            raise ValueError('Mixed registrations and subtree replacement require target XML proof')
        if self.subsystem_outputs and (self.removed or self.added):
            raise ValueError('Subsystem membership transition requires target inventory proof')

    def verify(self, outputs):
        if self.root_projection is not None:
            path, expected = self.root_projection
            if outputs.get(path) != expected:
                raise ValueError('Historical root differs from verified registration order')
        if not set(self.paths.values()) <= outputs.keys():
            raise ValueError('Missing projected subtree output')
        objects = self.target['objects']
        for oid in self.parents.keys() | (self.moving & objects.keys()) | self.added.keys():
            path = objects[oid]['definition']['path']
            if path not in outputs:
                raise ValueError('Missing projected declaration: '+path)
            node = _declaration(objects, oid, outputs[path])
            for kind, values in self.parents.get(oid, {}).items():
                inventory.verify_registration(node, kind, values)

    def verify_dependencies(self, outputs):
        self.modules.verify(outputs)
        for path, expected in self.subsystem_outputs.items():
            if outputs.get(path) != expected:
                raise ValueError('Missing or inconsistent dependent subsystem XML: '+path)

    def verify_sections(self, sections, outputs):
        """Check generated inventory against the declarations actually projected for this step."""
        objects = self.target['objects']
        for oid, row in objects.items():
            definition = row['definition']
            if not definition or definition['path'] not in outputs:
                continue
            name = _label(objects, oid)
            if sections.names.get(oid) != name:
                raise ValueError('Unexpected target declaration name: '+oid)
            node = _declaration(objects, oid, outputs[definition['path']])
            if (object_rows.inventory_supported(definition['kind'])
                    and object_rows.xml_suffix(node, name) != sections.sections[oid][1]):
                raise ValueError('Historical native feature path differs from XML: '+oid)

    def dump(self, original, *, actual=None, outputs=None):
        """Keep even nested names bound to the same owner. Versions are checked separately."""
        tree = ET.fromstring(original)
        rows = tree.find(D+'ConfigVersions')
        for row in list(rows):
            key = row.get('id')
            if key in self.removed:
                rows.remove(row)
            elif key in self.labels:
                before, after = self.labels[key]
                for child in row.iter(D+'Metadata'):
                    name = child.get('name', '')
                    if name != before and not name.startswith(before + '.'):
                        raise ValueError('Unverified source inventory name: '+key)
                    child.set('name', after + name[len(before):])
        def identities(root):
            result = {}
            versions = root.findall(D+'ConfigVersions')
            if len(versions) != 1 or len(root) != 1:
                raise ValueError('Expected one platform version inventory')
            for row in versions[0]:
                key = row.get('id')
                nested = {n.get('id'):n.get('name') for n in row}
                if (row.tag != D+'Metadata' or not key or key in result or not row.get('name')
                        or not row.get('configVersion') or len(nested) != len(row)
                        or any(n.tag != D+'Metadata' or len(n) or not n.get('id')
                               or not n.get('name') or n.get('configVersion') for n in row)):
                    raise ValueError('Ambiguous platform registration')
                result[key] = row.get('name'), nested
            return result
        if actual is None:
            return ET.tostring(tree, encoding='utf-8', xml_declaration=True)
        observed = identities(ET.fromstring(actual))
        if identities(tree) != observed:
            raise ValueError('Unverified platform subtree registrations')
        for oid, row in self.target['objects'].items():
            definition = row['definition']
            path = definition['path']
            if path in outputs:
                name, nested = observed[oid]
                if name != _label(self.target['objects'], oid):
                    raise ValueError('Unexpected target declaration name: '+oid)
                if object_rows.supports(definition['kind']):
                    if object_rows._children(_declaration(self.target['objects'], oid, outputs[path]), name) != nested:
                        raise ValueError('Unexpected nested platform registrations: '+oid)


def _insertions(added, objects, state, read, occupied, moving):
    """Derive declaration paths from registered class chains, never by file similarity."""
    definitions = {}
    chains = {oid:native_owner_paths.owner_chain(state, oid) for oid in added}
    for oid in sorted(added, key=lambda k:len(chains[k])):
        row = state['objects'][oid]
        parent = row['parent_id']
        if not chains[oid] or parent in moving or not objects[parent]['definition']:
            raise ValueError('Unverified parent for subtree replacement: '+oid)
        owner = objects[parent]['definition']
        kind = chains[oid][-1][1]
        name = inventory._native_name(read, oid)
        path = native_owner_paths.stored_path(owner['kind'], owner['path'], kind, name)
        if path.casefold() in occupied:
            raise ValueError('Conflicting subtree addition: '+path)
        occupied.add(path.casefold())
        definitions[oid] = dict(name=name,kind=kind,path=path)
        objects[oid] = dict(row,definition=definitions[oid])
    return definitions


def _subsystems(transition, data, source, paths, old, new, prefixes, seconds):
    """Git only selects candidates. Prove the MDObjectRef slots on both native sides."""
    bound = transition.dependents or rename_dependencies.bind(
        data, source, paths, new.state, old, new, prefixes, seconds)
    affected = transition.removed | transition.moving | transition.added.keys()
    tokens = {x.casefold() for x in prefixes | affected}
    for path in paths:
        original = bound.originals[path]
        key = bound.keys[path]
        definition = data['objects'][key]['definition']
        if definition['kind'] != 'Subsystem' or path != definition['path']:
            raise ValueError('Unverified subsystem declaration: '+path)
        _declaration(data['objects'],key,original)
        before = historical_types.body_bytes(old,key)
        after = historical_types.body_bytes(new,key)
        previous = historical_subsystem._split(before)[0]
        current = historical_subsystem._split(after)[0]
        if affected.isdisjoint(previous) and affected.isdisjoint(current):
            if any(name.casefold() in tokens for name in content.positions(original)):
                raise ValueError('Subsystem reference contradicts native membership: '+path)
            continue
        record = dict(definition,id=key)
        context = old,new,data
        versions = {key:repository_metadata.wire_version(data['entries'][key]['version'])}
        object_rows._owner(context,record,source,versions,after,new.state['objects'][key])
        name = _label(data['objects'],key)
        if 'prior_dump' in data:
            name = data['prior_dump'][3][key]
        result = historical_subsystem.project(
            context,record,original,before,after,{key:name},transition=transition)
        if result is None:
            raise ValueError('Unverified subsystem membership transition: '+path)
        transition.subsystem_outputs[path] = result


def plan(data, previous, state, old, new, links, candidates, source, *, compact_root=False, historical=False, module_projector=None):
    """Classify by identity before looking at paths or matching old and new names."""
    current, root = state['objects'], state['root_id']
    objects = data['objects']
    deleted = previous.keys() - current.keys()
    added = current.keys() - previous.keys()
    renamed = {}
    for oid in candidates & previous.keys() & current.keys() - {root}:
        definition = objects[oid]['definition']
        if not definition:
            continue
        try:
            name = inventory._native_name(new, oid)
        except ValueError:
            # Unknown formats still have to pass the ordinary stable-identity export.
            continue
        if name != definition['name']:
            renamed[oid] = name
    streams = ModuleDelta()
    if historical and module_projector:
        streams = modules(data, source, old, new, links, module_projector)
        if streams:
            historical_types.require_binding(data, source, old, new)
    if not (deleted or renamed or added or streams):
        return None
    removed = links.before.keys() - links.after.keys()
    if any(links.before[k] not in deleted for k in removed - streams.outgoing.keys()):
        raise ValueError('Unproven removal of a surviving owner stream')
    affected = set(renamed) | deleted
    children = {}
    for oid, row in previous.items():
        children.setdefault(row['parent_id'], []).append(oid)
    pending = list(renamed)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in affected:
                affected.add(child)
                pending.append(child)
    moving = {k for k, oid in links.after.items() if oid in affected}
    owner_ids = links.parents | {previous[k]['parent_id'] for k in affected - deleted}
    claims = scoped.selected_outputs(data, moving | removed | owner_ids)
    paths = {p:k for p,k in claims.items() if k in moving or k in removed}
    branches = {objects[i]['definition']['path'][:-4].casefold() for i in affected}
    for path in (data['files'].keys() - paths.keys() if branches else ()):
        prefix = path.casefold()
        while '/' in prefix:
            prefix = prefix.rsplit('/',1)[0]
            if prefix in branches:
                raise ValueError('Unverified file in source subtree: '+path)
    original = {}
    if hasattr(source, 'read_files'):
        source.read_files({p:data['files'][p] for p in paths}, original.__setitem__)
    else:
        original = {p:frozen_bytes(source, p, data['files'][p]) for p in paths}
    target = dict(data, objects=dict(objects), entries=dict(data['entries']), files=dict(data['files']))
    definitions = target['objects']
    labels, moves, aliases = {}, {}, set()
    for oid in deleted:
        definitions.pop(oid)
    for key in removed:
        if hasattr(old,'state'):
            entry = data['entries'][key]
            if entry['version'] != (previous[key]['local'] if key in previous else
                                    previous[links.before[key]]['externals'][key]):
                raise ValueError('Deleted entry has a foreign native token')
            historical_types.body_bytes(old,key)
        target['entries'].pop(key)
    for path in paths:
        target['files'].pop(path)
    chains = {oid:native_owner_paths.owner_chain(dict(objects=objects, root_id=root), oid) for oid in affected}
    for oid in sorted(affected, key=lambda i:len(chains[i])):
        row = objects[oid]
        parent = row['parent_id']
        definition = row['definition']
        name, kind, path = (definition[k] for k in ('name','kind','path'))
        def canonical(records, label):
            owner = records[parent]['definition']
            if not owner:
                raise ValueError('Missing structural parent: '+parent)
            return native_owner_paths.stored_path(owner['kind'], owner['path'], kind, label)
        if (not chains[oid] or chains[oid][-1][1] != kind or canonical(objects, name) != path
                or inventory._native_name(old, oid) != name or paths.get(path) != oid):
            raise ValueError('Invalid source owner, name or path: '+oid)
        node = _declaration(objects, oid, original[path])
        if oid in deleted:
            for key in row['entries']:
                for output in data['entries'][key]['outputs']:
                    if paths.get(output) != key or (output != path and not output.startswith(path[:-4]+'/')):
                        raise ValueError('Deleted output outside canonical subtree: '+output)
            continue
        label = renamed.get(oid, name)
        if label != name:
            aliases.update(compiled_graph.generated_type_aliases(dict(node=node)))
        dest = canonical(definitions, label)
        if label != name and label.casefold() == name.casefold():
            raise ValueError('Case-only move requires a separate Windows checkout: '+path)
        if inventory._native_name(new, oid) != label:
            raise ValueError('Unexpected target identity: '+oid)
        definitions[oid] = dict(row, definition=dict(definition, path=dest, name=label))
        for key in row['entries']:
            entry = data['entries'][key]
            labels[key] = _label(objects, oid), _label(definitions, oid)
            outputs = []
            for p in entry['outputs']:
                if p != path and not p.startswith(path[:-4]+'/'):
                    raise ValueError('Output outside canonical owner: '+p)
                moved = dest[:-4]+p[len(path)-4:]
                if moved in target['files'] or moved in paths:
                    raise ValueError('Conflicting subtree path: '+moved)
                moves[p] = moved
                target['files'][moved] = data['files'][p]
                outputs.append(moved)
            target['entries'][key] = dict(entry, outputs=outputs)
    occupied = {p.casefold() for p in target['files']}
    if len(occupied) != len(target['files']):
        raise ValueError('Case-insensitive subtree collision')
    occupied.update(p.casefold() for p in paths)
    occupied.update(p.casefold() for p in streams.outputs)
    incoming = _insertions(added, definitions, state, new, occupied, moving)
    inventory.verify_subtrees(previous, affected, old, objects, original, state['platform'])
    parents, registrations = {}, {}
    projected_root = None
    for oid in owner_ids:
        definition = objects[oid]['definition']
        if not definition:
            raise ValueError('Opaque structural parent: '+oid)
        mixed = oid == root and historical and bool(added and deleted) and not moving
        if mixed:
            if previous is not old.state['objects'] or state is not new.state or root not in candidates:
                raise ValueError('Unbound historical root transition')
            before, after = historical_types.body_bytes(old, root), historical_types.body_bytes(new, root)
        else:
            before, after = old(oid)[1], new(oid)[1]
        plans = inventory.registrations(oid, definition['kind'], before, after,
                                        previous, current, state['platform'], renamed=moving,
                                        compact_root=mixed or (compact_root and not affected and oid == root))
        registrations[oid] = plans
        path = definition['path']
        if claims.get(path) != oid:
            raise ValueError('Missing structural parent output: '+oid)
        raw = original.get(path) or frozen_bytes(source, path, data['files'][path])
        node = _declaration(objects, oid, raw)
        if mixed and any(inventory.reordered(a,b,previous,current) for a,b in plans.values()):
            # Also bind the final step, which consumes a ready Git tree without running the exporter.
            scoped.verify_root_properties(root, state['platform'], before, after, historical=True)
            projected_root = path, inventory.replace_registrations(
                raw, root, objects, definitions, plans, read_before=old, read_after=new)
        parents[oid] = {}
        for kind, (left, right) in plans.items():
            inventory.verify_registration(node, kind, inventory.names(objects, kind, left, parent=oid, read=old))
            parents[oid][kind] = inventory.names(definitions, kind, right, parent=oid, read=new)
    for oid in {current[k]['parent_id'] for k in added} & added:
        kind = incoming[oid]['kind']
        groups = inventory.registered(oid, kind, new(oid)[1], current, state['platform'])
        classes = inventory._registered_classes(kind)
        parents[oid] = {classes[cls]:inventory.names(definitions, classes[cls], children)
                        for cls, children in groups.items() if children}
    transition = Transition(target, removed, moving, moves, parents, labels, registrations, links,
                            incoming, renamed, candidates & links.before.keys() & links.after.keys(),
                            frozenset(p for p, key in paths.items() if key in removed),
                            root_projection=projected_root, modules=streams)
    history = 'type_binding' in data or hasattr(old,'source_generation')
    if not affected and (not history or not added):
        return transition
    # A dependency outside the selected declarations needs a separate projection proof.
    # Descendant labels are qualified by the branch. A bare form name such as
    # Main would also match unrelated MainTable fields throughout the workspace.
    tokens = affected | {objects[i]['definition']['name'] for i in affected
                         if previous[i]['parent_id'] not in affected}
    prefixes = {_label(objects,i) for i in affected}
    transition.former_names = frozenset(prefixes | aliases)
    tokens.update(prefixes)
    if history:
        tokens.update(added)
    ignored = paths.keys() | {objects[i]['definition']['path'] for i in parents if i in objects} | {'ConfigDumpInfo.xml'}
    started = perf_counter()
    if hasattr(source, 'git'):
        pattern = '*.xml' if affected else 'Subsystems/*.xml'
        external = scoped._git_xml_matches(source, tokens, ignore_case=True, pattern=pattern) - ignored
    else:
        tokens = [s.casefold() for s in tokens]
        external = set()
        for path in data['files'].keys() - ignored:
            if path.endswith('.xml'):
                text = frozen_bytes(source, path, data['files'][path]).decode('utf-8-sig').casefold()
                if any(token in text for token in tokens):
                    external.add(path)
    elapsed = perf_counter() - started
    # A subsystem can acquire its first reference here and be absent from Git search.
    members = {p for p in external if p.startswith('Subsystems/') and declaration_name_projection.accepts(p)}
    if history and (added or deleted):
        for oid in transition.changed - affected:
            definition = objects.get(oid,{}).get('definition')
            if definition and definition['kind']=='Subsystem':
                members.add(definition['path'])
    if external and affected and not deleted and hasattr(source,'git'):
        transition.dependents = rename_dependencies.bind(
            data, source, external | members, state, old, new, transition.former_names, elapsed)
    if history:
        if members:
            historical_types.require_binding(data,source,old,new)
            if previous is not old.state['objects'] or state is not new.state:
                raise ValueError('Unbound subsystem transition states')
            _subsystems(transition,data,source,members,old,new,prefixes,elapsed)
        if transition.dependents:
            transition.dependents.expected = transition.subsystem_outputs
        if deleted:
            external.difference_update(transition.subsystem_outputs)
    if external and affected and not transition.dependents:
        raise ValueError('Unverified external XML dependency: '+min(external))
    return transition
