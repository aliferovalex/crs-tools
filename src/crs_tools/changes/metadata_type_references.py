"""Resolve metadata Type names against source bodies or final declarations."""
import re
import uuid
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import native_references
from crs_tools.metadata import native_object_profiles as profiles
from crs_tools.metadata import native_tabular
from crs_tools.changes import serialization_context as contexts
from crs_tools.formats import xml_type_text as types
from crs_tools.metadata import metadata_type_sets as type_sets
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames

CONFIG_NAMESPACE=types.CONFIG_NAMESPACE
CORE_NAMESPACE=types.Q[1:-1]

# The compiler's type_pattern_items uses these keys alongside reference TypeIds.
PRIMITIVE_ORDER={
    'B':('5d800000-0000-0000-0000-000000000000',(1,),((xml_qnames.XSD,'boolean'),)),
    'S':('9c000000-0000-0000-0000-000000000000',(1,3),((xml_qnames.XSD,'string'),)),
    'D':('aa000000-0000-0000-0000-000000000000',(1,2),((xml_qnames.XSD,'dateTime'),)),
    'N':('af000000-0000-0000-0000-000000000000',(1,4),((xml_qnames.XSD,'decimal'),)),
    'L':('f0000000-0000-0000-0000-000000000000',(1,),((CORE_NAMESPACE,'Null'),)),
    'R':('40000000-0000-0000-0000-000000000000',(1,3),((xml_qnames.XSD,'base64Binary'),(CORE_NAMESPACE,'BinaryData'))),
}
PRIMITIVE_XML_KEYS={name:key for key,_,names in PRIMITIVE_ORDER.values() for name in names}
QUALIFIER_TAGS={types.Q+kind+'Qualifiers' for kind in ('String','Number','Date','BinaryData')}


def reference_definition(value):
    prefix,*names=value.removeprefix('cfg:').split('.')
    if not value.startswith('cfg:') or not names or any(not re.fullmatch(r'[^\W\d]\w{0,79}',name) for name in names):
        raise ValueError('Unsupported metadata reference type: '+value)
    candidates=[]
    for kind in profiles.profiles():
        if len(names)!=len(profiles.generated_owner_chain(kind)):continue
        category=profiles.reference_types(kind).get(prefix)
        if category is not None:candidates.append((kind,'.'.join(names),category))
    if len(names)==2:
        for kind in native_tabular.kinds():
            for category in ('TabularSection','TabularSectionRow'):
                if prefix==profiles.xml_kind(kind)+category:candidates.append((kind,names[0],category,names[1]))
    if len(candidates)!=1:raise ValueError('Unsupported metadata reference type: '+value)
    return candidates[0]


def reference_name(value):
    return reference_definition(value)[:2]


def required(xml,index=None):
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>limits.get('export_file_bytes') or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid metadata type XML')
    root,scopes=xml_namespaces.parse(xml)
    return required_nodes(root.iter(),index,scopes)


def declared_type(node,scopes):
    """Canonical internal key for a namespace-qualified XML type value."""
    namespace,name=type_qname(node,scopes)
    return 'cfg:'+name if namespace==CONFIG_NAMESPACE else None


def type_qname(node,scopes):
    return types.canonical(xml_qnames.qname(types.text(node),xml_namespaces.context(scopes,node)))


def required_nodes(nodes,index,scopes):
    """Read declared types uniformly, independently of their containing property."""
    result=set()
    for node in nodes:
        if node.tag not in (types.Q+'Type',types.Q+'TypeSet'):continue
        value=declared_type(node,scopes)
        if value is not None:
            if index is not None:index.reference(value)
            elif value not in type_sets.profile():reference_name(value)
            result.add(value)
    return result


def resolve(xml,request):
    return resolve_required(required(xml,request.get('_compiled_types')),request)


def resolve_required(refs,request,storage=None):
    """Resolve a classified set of types for metadata or form declarations."""
    if not refs:return {}
    if '_compiled_types' in request:return request['_compiled_types'].resolve_required(refs)
    reader=native_references.catalog(request)
    if storage is None and contexts.has_storage(request):storage=contexts.storage(request,'Metadata references require current version storage')
    if any(ref not in type_sets.profile() for ref in refs):
        from crs_tools.repository import external_data
        storage=external_data.version_index(storage)
    return {ref:(type_sets.profile()[ref] if ref in type_sets.profile() else reader.type_id(*reference_definition(ref),storage=storage)) for ref in sorted(refs)}


def object_ids(xml,reader):
    return required_object_ids(required(xml,reader.request.get('_compiled_types')),reader)


def required_object_ids(refs,reader,storage=None):
    if '_compiled_types' in reader.request:return reader.request['_compiled_types'].object_ids_required(refs)
    if storage is None and contexts.has_storage(reader.request):storage=contexts.storage(reader.request,'Type-set dependencies require current version storage')
    return {reader.select(*reference_name(ref),label='Referenced type').object_id for ref in refs if ref not in type_sets.profile()}|type_sets.dependencies(refs,reader,storage)


def reference_kinds():
    result=set(native_tabular.kinds())
    for kind in profiles.profiles():
        if profiles.reference_types(kind):result.add(kind)
    return result


def needs_storage(xml,context,oid):
    """Removing the last XML reference still requires its source definition."""
    if required(xml):return True
    from crs_tools.repository import metadata_context
    from crs_tools.metadata import metadata_identifiers
    objects=metadata_context.context_objects(context)
    if oid not in objects:return False
    classes={metadata_identifiers.class_id(kind) for kind in reference_kinds()}
    return any(flag==0 and key in objects and s.val(objects[key][0][2]) in classes for key,flag in s.metadata_relations(objects[oid][0][14]).items())


def type_patterns(node):
    if not isinstance(node,list):return
    if node and not isinstance(node[0],list) and s.val(node[0])=='Pattern':
        yield node
    for child in node:yield from type_patterns(child)


def type_atoms(node):
    """Yield the UUID atoms in native reference Type patterns."""
    for pattern in type_patterns(node):
        for arm in pattern[1:]:
            if isinstance(arm,list) and arm and not isinstance(arm[0],list) and s.val(arm[0])=='#':
                if len(arm)!=2 or not isinstance(arm[1],s.Atom):
                    raise ValueError('Invalid native reference Type pattern')
                yield arm[1]


def type_ids(node):
    return {str(uuid.UUID(s.val(atom))) for atom in type_atoms(node)}


def verify_type_retarget(key,bindings,before,after):
    source = type_ids(before)
    target = type_ids(after)
    if not bindings.keys() <= source or target != ((source-bindings.keys())|set(bindings.values())):
        raise ValueError('Compiled record did not bind its replacement generated types: '+key)


def replacement_types(names,source,target,replacements):
    """Resolve equivalent XML type names through reviewed owner replacements."""
    types={}
    for name in sorted(names):
        old_type,old_owner=source.reference(name)
        if old_owner not in replacements:
            continue
        new_type,new_owner=target.reference(name)
        if replacements[old_owner]==new_owner and old_type!=new_type:
            if types.setdefault(old_type,new_type)!=new_type:
                raise ValueError('Conflicting replacement TypeId: '+old_type)
    return types


def alternative_order(before,after):
    """Return a changed order only for canonical, distinct alternatives."""
    if (len(before)<2 or len(after)!=len(before) or None in before or None in after
            or before!=sorted(set(before)) or len(set(after))!=len(after)):
        return ()
    order=sorted(range(len(after)),key=after.__getitem__)
    return order if order!=list(range(len(after))) else ()


def type_replacement_sites(node,types):
    """Find every occurrence of each reviewed replacement in typed slots."""
    sites=[]
    found=set()
    for atom in type_atoms(node):
        type_id=str(uuid.UUID(s.val(atom)))
        if type_id in types:
            found.add(type_id)
            sites.append((atom,types[type_id]))
    if found!=types.keys():
        raise ValueError('Replacement TypeId is missing from native type slots')
    return sites


def native_alternative_key(arm):
    if (not isinstance(arm,s.Group) or not arm or not all(isinstance(item,s.Atom) for item in arm)
            or not arm[0].quoted):
        return None
    code=s.val(arm[0])
    if code=='#' and len(arm)==2 and not arm[1].quoted:
        return s.val(arm[1])
    if code in PRIMITIVE_ORDER:
        key,widths,_=PRIMITIVE_ORDER[code]
        if len(arm) in widths:
            return key
    return None


def type_replacement_edits(text,node,types,*,ordered=False):
    """Keep exact native bytes while changing verified TypeIds and arm positions."""
    sites=type_replacement_sites(node,types)
    edits={atom.start:(atom.start,atom.end if atom.quoted else atom.start+len(s.val(atom)),
                       s.render(s.atom(value,atom.quoted))) for atom,value in sites}
    if not ordered:
        return list(edits.values())
    for pattern in type_patterns(node):
        arms=pattern[1:]
        before=[native_alternative_key(arm) for arm in arms]
        affected=[edits.get(arm[1].start) if key is not None and s.val(arm[0])=='#' else None
                  for arm,key in zip(arms,before)]
        after=[edit[2] if edit else key for edit,key in zip(affected,before)]
        order=alternative_order(before,after)
        if not order:
            continue
        replacements=[]
        for arm,edit in zip(arms,affected):
            if edit:
                start,end,value=edits.pop(edit[0])
                replacements.append(text[arm.start:start]+value+text[end:arm.end])
            else:
                replacements.append(text[arm.start:arm.end])
        edits.update((arm.start,(arm.start,arm.end,replacements[position])) for arm,position in zip(arms,order))
    return list(edits.values())


def source_owners(request,source,layout,relations,oid,source_generated,*,strict=True):
    """Prove source dependencies using mapped properties and generated types."""
    from crs_tools.metadata import metadata_identifiers
    managed=set();all_types=type_ids(source);old_types=all_types-set(type_sets.profile().values())
    old_groups={name for name,value in type_sets.profile().items()
                if value in all_types and type_sets.groups()[name] is not None}
    from crs_tools.metadata import native_object_reader
    managed.update(native_object_reader.reference_dependencies(source,layout,oid))
    if '_source_types' in request:
        index=request['_source_types'];matched=set()
        for value in old_types:
            owner=index.owner_for_generated(value)
            if owner is not None:
                matched.add(value)
                if owner!=oid:managed.add(owner)
        managed.update(index.object_ids_required(old_groups))
        if strict and matched!=old_types:raise ValueError('Source generated reference types lack verified declarations')
        return managed
    if old_types or old_groups:
        reader=native_references.Catalog(request)
        storage=contexts.storage(request,'Source type dependencies require current version storage') if contexts.has_storage(request) else None
        managed.update(type_sets.dependencies(old_groups,reader,storage))
    if old_types:
        kinds=reference_kinds();matched=set()
        # A self reference has no separate repository dependency.
        own=set(source_generated)
        identity=next((entry for entry in reader.targets.targets if entry.object_id==oid),None)
        if identity is not None:
            kind=metadata_identifiers.class_labels().get(identity.class_id)
            if kind in native_tabular.kinds():
                own.update(value for pair in native_tabular.generated_types(source,kind,
                    identity,native_references.feature_ids(reader.source[oid][0])).values() for value in pair)
        matched.update(old_types & own)
        for identity in reader.targets.targets:
            kind=metadata_identifiers.class_labels().get(identity.class_id)
            if kind not in kinds or identity.object_id==oid or relations.get(identity.object_id)!=0:continue
            entry=reader.load(identity,storage,label='Source reference type')
            values=native_references.known_generated_ids(entry,kind,request['platform']) & old_types
            if values:matched.update(values);managed.add(identity.object_id)
        if strict and matched!=old_types:raise ValueError('Source generated reference types lack verified repository dependencies')
    return managed


def reconcile(request,source,target,layout,relations,oid,xml,source_generated):
    """Replace only proven structured dependencies; retain opaque relations."""
    managed=source_owners(request,source,layout,relations,oid,source_generated)
    final=object_ids(xml,native_references.catalog(request))
    from crs_tools.metadata import native_object_reader
    target_relations=native_object_reader.reference_dependencies(target,layout,oid)
    final.update(target_relations)
    # A target may still use an owner through another structured property.
    atoms=set()
    def collect(node):
        if isinstance(node,list):
            for child in node:collect(child)
        else:atoms.add(s.val(node))
    collect(target)
    for key in managed:
        if relations.get(key)==0 and key not in final and key not in atoms:relations.pop(key)
    for key in final:
        if key!=oid:relations.setdefault(key,target_relations.get(key,0))
    return relations


UUID_BYTES = re.compile(rb'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.IGNORECASE)


def matching_types(body, candidates, deleted_types):
    """Find selected TypeIds in a native metadata body."""
    if not any(match[0].lower() in candidates for match in UUID_BYTES.finditer(body)):
        return set()
    nodes = s.Parser(body.decode('utf-8-sig')).documents()
    return type_ids(nodes) & deleted_types


def validate_final_types(bodies, deleted_types):
    """Check typed links in effective bodies, including bodies outside the packet."""
    if not deleted_types:
        return
    candidates = {value.encode('ascii') for value in deleted_types}
    for oid, body in bodies:
        found = matching_types(body, candidates, deleted_types)
        if found:
            identities = ','.join(sorted(found))
            raise ValueError(f'Final native body type references deleted metadata: {oid} ({identities})')
