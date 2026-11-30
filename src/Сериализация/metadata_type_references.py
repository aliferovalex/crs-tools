"""Resolve metadata Type names against source bodies or final declarations."""
import re
import uuid
import native_metadata as s
import native_references
import native_object_profiles as profiles
import native_tabular
import serialization_context as contexts
import xml_type_text as types
import metadata_type_sets as type_sets
import xml_namespaces
import xml_qnames

CONFIG_NAMESPACE=types.CONFIG_NAMESPACE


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
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>s.MAX_BYTES or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid metadata type XML')
    root,scopes=xml_namespaces.parse(xml)
    return required_nodes(root.iter(),index,scopes)


def declared_type(node,scopes):
    """Canonical internal key for a namespace-qualified XML type value."""
    value=types.text(node)
    namespace,name=types.canonical(xml_qnames.qname(value,xml_namespaces.context(scopes,node)))
    return 'cfg:'+name if namespace==CONFIG_NAMESPACE else None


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
        import external_data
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
    import metadata_context,metadata_identifiers
    objects=metadata_context.context_objects(context)
    if oid not in objects:return False
    classes={metadata_identifiers.class_id(kind) for kind in reference_kinds()}
    return any(flag==0 and key in objects and s.val(objects[key][0][2]) in classes for key,flag in s.metadata_relations(objects[oid][0][14]).items())


def type_ids(node):
    result=set()
    def visit(value):
        if not isinstance(value,list):return
        if value and not isinstance(value[0],list) and s.val(value[0])=='Pattern':
            for arm in value[1:]:
                if isinstance(arm,list) and arm and s.val(arm[0])=='#':
                    if len(arm)!=2:raise ValueError('Invalid native reference Type pattern')
                    result.add(str(uuid.UUID(s.val(arm[1]))))
        for child in value:visit(child)
    visit(node);return result


def source_owners(request,source,layout,relations,oid,*,strict=True):
    """Prove source dependencies using mapped properties and generated types."""
    import metadata_identifiers
    managed=set();all_types=type_ids(source);old_types=all_types-set(type_sets.profile().values())
    old_groups={name for name,value in type_sets.profile().items()
                if value in all_types and type_sets.groups()[name] is not None}
    import native_object_reader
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
        own={s.val(source[1][slot]) for slot in layout['generated_slots']}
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


def reconcile(request,source,target,layout,relations,oid,xml):
    """Replace only proven structured dependencies; retain opaque relations."""
    managed=source_owners(request,source,layout,relations,oid)
    final=object_ids(xml,native_references.catalog(request))
    import native_object_reader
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
