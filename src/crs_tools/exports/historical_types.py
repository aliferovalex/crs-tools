"""Resolve only requested historical TypeIds against a pinned predecessor and native changes."""
from dataclasses import dataclass

from crs_tools.changes import metadata_targets, native_owner_paths, native_references, type_name_projection
from crs_tools.compiler import export_xml
from crs_tools.exports import partial_baseline
from crs_tools.formats import native_metadata
from crs_tools.formats.xml_qnames import MD, XR
from crs_tools.metadata import compiled_graph, metadata_structure, native_object_profiles
from crs_tools.metadata import native_features, native_identity, native_tabular
from crs_tools.repository.cf_versions import digest
from crs_tools.storage.frozen_inputs import frozen_bytes


class Unavailable(ValueError):
    """The selected version lacks a supported type binding."""


@dataclass(frozen=True)
class Binding:
    owner: str
    kind: str
    name: str
    path: str
    alias: str


def body_bytes(view, key):
    raw = view(key)[1]
    if digest(raw) != view.state['entries'][key]:
        raise ValueError('Historical type body checksum mismatch')
    return raw


def registered(view, ids):
    state = view.state
    chains = [native_owner_paths.owner_chain(state, oid) for oid in sorted(ids)]
    if not all(chains):
        raise ValueError('Unregistered historical type owner')
    def read(key):
        return None, body_bytes(view, key)
    return {oid:(kind,name,path) for oid,kind,name,path in native_owner_paths.declarations(
        state, read, state['platform'], chains, None, label='Historical type')}


def _native_types(view, oid, kind, name):
    """Read the selected body, even if a different revision has the same owner name."""
    obj = view.state['objects'][oid]
    runtime = metadata_structure.profile(kind)['runtime_name']
    target = metadata_targets.Target(oid, obj['class_id'], obj['parent_id'], native_metadata.ZERO, name)
    body = native_references.generated_body(body_bytes(view,oid))
    layout = native_object_profiles.layout(runtime, view.state['platform'])
    owner = native_references.owner_ids(body,target,layout)
    features = frozenset(native_features.features(body,native_object_profiles.generated_layout(body,layout)))
    if features.intersection((*owner,oid,native_metadata.ZERO)):
        raise ValueError('Historical generated and subordinate identities overlap')
    sections = {}
    if runtime in native_tabular.kinds():
        sections = native_tabular.section_identities(body,runtime,target,features,owner_ids=owner)
    return body,layout,owner,features,sections


def verify_features(view, record):
    """Check linked XML only against its own revision, never against a later declaration."""
    body,_,_,actual,sections = _native_types(view,record['id'],record['kind'],record['name'])
    declared = set(compiled_graph.features(record))
    named = compiled_graph.named_features(record)
    # Older chart profiles have no command slots. Verify those commands by their native identities.
    if record['kind'] == 'ChartOfAccounts':
        for chain,uid in named.items():
            if len(chain)==1 and chain[0][0]==MD+'Command' and uid not in actual:
                native_identity.common_identity([body],uid,chain[0][1])
                declared.remove(uid)
    if actual != declared:
        raise ValueError('Historical subordinate UUIDs differ from native body')
    tables = {chain[0][1]:uid for chain,uid in named.items()
              if len(chain)==1 and chain[0][0]==MD+'TabularSection'}
    if tables != {name:row[0] for name,row in sections.items()}:
        raise ValueError('Historical tabular identities differ from native body')


def _aliases(view, oid, declaration, wanted):
    kind, name, path = declaration
    state = view.state
    obj = state['objects'][oid]
    runtime = metadata_structure.profile(kind)['runtime_name']
    if obj['parent_id'] != state['root_id'] or runtime not in native_object_profiles.profiles():
        raise Unavailable('Unsupported historical type owner: '+kind)
    _,layout,generated,features,sections = _native_types(view,oid,kind,name)
    if not generated:
        raise Unavailable('Unsupported historical type layout: '+kind)
    found = {}
    for prefix, category in native_object_profiles.reference_types(runtime).items():
        value = native_references.owner_type_id(layout, generated, features, category)
        if value in wanted:
            found[value] = Binding(oid, kind, name, path, 'cfg:'+prefix+'.'+name)
    if set(generated[::2]) & wanted != found.keys():
        raise Unavailable('Unsupported generated type category')
    for section,(_,pairs) in sections.items():
        for category,value in zip(('TabularSection','TabularSectionRow'),pairs[::2]):
            if value in wanted:
                found[value] = Binding(oid,kind,name,path,'cfg:'+kind+category+'.'+name+'.'+section)
    return found


def pinned_declaration(index, source, view, oid, declaration):
    kind, name, path = declaration
    definition = index['objects'][oid]['definition']
    row = index['files'][path]
    if (definition != dict(kind=kind, name=name, path=path)
            or row['owner_ids'] != [oid] or index['entries'][oid]['outputs'] != [path]):
        raise ValueError('Foreign historical type declaration')
    xml = frozen_bytes(source, path, row)
    identity, node = export_xml.declaration(xml.decode('utf-8-sig'))
    if identity != (kind,oid,name):
        raise ValueError('Foreign historical type identity')
    record = dict(definition, node=node, id=oid, parent_id=view.state['root_id'])
    compiled_graph.generated(record)
    return record


def _verify_xml(index, source, view, item, value):
    oid = item.owner
    record = pinned_declaration(index, source, view, oid, (item.kind,item.name,item.path))
    node = record['node']
    if compiled_graph.generated_type_aliases(record).get(item.alias) != value:
        raise ValueError('Historical type alias differs from the native owner')
    verify_features(view,record)
    generated, = [n for n in node.iter(XR+'GeneratedType') if n.get('name') == item.alias[4:]]
    runtime = metadata_structure.profile(item.kind)['runtime_name']
    prefix = item.alias.split('.')[0][4:]
    category = (prefix[len(item.kind):] if item.alias.count('.') == 2
                else native_object_profiles.reference_types(runtime)[prefix])
    if (generated.get('category') != category
            or type_name_projection.native_binding(record,item.alias,view.state['platform'],body_bytes(view,oid)) != value):
        raise ValueError('Historical type category or native binding differs')


def require_binding(index, source, left, right):
    old, new = left.state, right.state
    keys = ('repository_id','root_id','platform')
    binding = (source.tree, left.source_generation, left.number, left.version, *(old[k] for k in keys))
    if (not left.source_generation or index.get('type_binding') != binding
            or left.source_generation != right.source_generation or left.header != right.header
            or left.number+1 != right.number or left.version == right.version
            or any(old[k] != new[k] for k in keys)
            or any(v.state['repository_version'] != v.version or v.state['repository_number'] != v.number
                   for v in (left,right))):
        raise ValueError('Foreign historical type context')


def resolve(index, source, left, right, touched, before, after):
    """Never infer a target name from Git. The target need not have a commit yet."""
    require_binding(index, source, left, right)
    old, new = left.state, right.state
    wanted = before | after
    a, b = old['objects'], new['objects']
    if any(value in a or value in b for value in wanted):
        raise ValueError('Object UUID used as a TypeId')
    owners = index['type_owners']
    prior = partial_baseline.unique_type_owners(owners, {v for v in wanted if owners.get(v)})
    if not before <= prior.keys():
        raise Unavailable('Missing historical TypeId owner')
    changed = set()
    for oid in set(touched) | set(prior.values()):
        if oid in a and oid in b:
            if any(a[oid][k] != b[oid][k] for k in ('parent_id','class_id')):
                raise ValueError('Historical type owner changed class or parent')
            if old['entries'][oid] == new['entries'][oid]:
                continue
            if oid != new['root_id'] and a[oid]['local'] == b[oid]['local']:
                raise ValueError('Historical type body changed under the same version')
        changed.add(oid)
    previous = {}
    for oid, declaration in registered(left,set(prior.values())).items():
        values = {v for v, owner in prior.items() if owner == oid}
        proven = _aliases(left,oid,declaration,values)
        if values != proven.keys():
            raise ValueError('TypeId differs from historical native origin')
        for value,item in proven.items():
            _verify_xml(index,source,left,item,value)
            previous[value] = item

    # Overlay only changed candidates. A ValueId or a reference in the body is not ownership.
    candidates = {oid for v,oid in prior.items() if v in after and oid not in changed}
    needles = [value.encode('ascii') for value in after]
    for oid in changed:
        if oid != new['root_id'] and oid in b and needles:
            body = body_bytes(right,oid).lower()
            if any(value in body for value in needles):
                candidates.add(oid)
    current = {}
    for oid, declaration in registered(right,candidates).items():
        for value,item in _aliases(right,oid,declaration,after).items():
            if value in current:
                raise ValueError('Ambiguous historical TypeId: '+value)
            if oid not in changed and previous.get(value) != item:
                raise ValueError('Unchanged type owner differs from the predecessor')
            current[value] = item
    if after != current.keys():
        raise Unavailable('Missing target TypeId owner')
    return {k:previous[k] for k in before}, current
