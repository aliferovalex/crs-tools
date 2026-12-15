"""Repository links read from compiled identities, never application writers."""
import re

import common_attribute_references
import compiled_graph
import configuration_export
import metadata_identifiers
import metadata_type_references
import native_configuration_reader
import native_metadata as s
import xml_namespaces
import xml_qnames


UUID_BYTES = re.compile(rb'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.IGNORECASE)


def matching_types(body, candidates, deleted_types):
    """Find selected TypeIds in a native metadata body."""
    if not any(match[0].lower() in candidates for match in UUID_BYTES.finditer(body)):
        return set()
    nodes = s.Parser(body.decode('utf-8-sig')).documents()
    return metadata_type_references.type_ids(nodes) & deleted_types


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


def generated_owners(record):
    result={}
    def visit(node,owner):
        if 'uuid' in node.attrib:owner=compiled_graph.identifier(node.get('uuid'))
        if node.tag==compiled_graph.XR+'GeneratedType':
            for key in ('TypeId','ValueId'):
                value=node.findtext(compiled_graph.XR+key)
                if value:result.setdefault(owner,set()).add(compiled_graph.identifier(value))
        for child in node:visit(child,owner)
    visit(record['node'],record['id']);return result


def validate_surviving_types(source,target):
    old=generated_owners(source);new=generated_owners(target)
    surviving={target['id'],*compiled_graph.features(target)}
    for owner in old.keys() & surviving:
        if old[owner]!=new.get(owner,set()):raise ValueError('Compiler changed generated identity of a surviving metadata object')


def identity_owner(index,value):
    if value in index.inventory:return value
    owner=index.owner_for_generated(value)
    if owner is not None:return owner
    oid=index.feature_owners.get(value)
    if oid is not None:
        index.facts(oid)
        return value if index.inventory[oid]['kind']=='Configuration' else oid
    return None


def validate_reference_changes(source, target, before, after, object_id, *, label='configuration'):
    """Allow changed reference counts only for identities proven on each side.

    Callers remove stored collection entries first. The owner's own UUIDs and
    unknown native constants remain protected; application slots are not read
    or written here. Full compiler round-trip verification remains mandatory.
    """
    for value in before.keys() | after.keys():
        removed = (value in source.inventory or value in source.owners or value in source.feature_owners) and not (
            value in target.inventory or value in target.owners or value in target.feature_owners)
        if before.get(value, 0) == after.get(value, 0) and not removed:
            continue
        for index, counts in ((source, before), (target, after)):
            if not counts.get(value, 0):
                continue
            owner = identity_owner(index, value)
            if (owner is None or owner == object_id or owner not in index.inventory
                    or index.feature_owners.get(value) == object_id):
                raise ValueError('Compiler changed undeclared '+label+' references: '+value)
            index.facts(owner)


def without_collections(counts,groups):
    """Stored class/member UUID occurrences are ownership, not references."""
    result=counts.copy()
    for cls,children in groups.items():
        result[cls]-=1
        for child in children:result[child]-=1
    return result


def _default_role_names(record):
    q=configuration_export.Q
    tag=q+'Properties/'+q+'DefaultRoles'
    properties=record['node'].findall(tag)
    if not properties:
        return ()
    error='Invalid XML Configuration DefaultRoles'
    if len(properties)!=1:
        raise ValueError(error)
    if not len(properties[0]):
        if (properties[0].text or '').strip():
            raise ValueError(error)
        return ()
    root,scopes=xml_namespaces.parse(configuration_export.object_xml(record))
    roles=root[0].find(tag)
    names=[]
    for role in roles:
        value=(role.text or '').strip()
        kind,_,name=value.partition('.')
        typ=role.get(xml_qnames.XSI+'type')
        if (role.tag!=compiled_graph.XR+'Item' or len(role) or kind!='Role' or not name
                or set(role.attrib)!={xml_qnames.XSI+'type'}
                or xml_qnames.qname(typ,scopes[role])!=(xml_namespaces.READABLE,'MDObjectRef')):
            raise ValueError(error)
        names.append(name)
    if len(set(names))!=len(names):
        raise ValueError(error)
    return tuple(names)


def _resolve_default_roles(index, root, names):
    if not names:
        return ()
    role_class=metadata_identifiers.class_id('Role')
    candidates={name:[] for name in names}
    for oid in index.facts(root).children.get(role_class,()):
        record=index.inventory.get(oid)
        if record is None:
            name=s.val(index.context[oid][0][9])
        else:
            name=record['name']
        if name in candidates:
            candidates[name].append(oid)
    if any(len(values)!=1 for values in candidates.values()):
        raise ValueError('Missing or ambiguous Configuration default role identity')
    return tuple(candidates[name][0] for name in names)


def default_role_marker_counts(source, target, documents, root):
    """Prove the two role lists before excluding their wrapper UUID counts."""
    indices=(source,target)
    declared=[_default_role_names(index.inventory[root]) for index in indices]
    if not any(declared):
        return (0,0)
    for index,names,body in zip(indices,declared,documents):
        expected=_resolve_default_roles(index,root,names)
        if native_configuration_reader.default_roles(body,root,index.platform)!=expected:
            raise ValueError('Compiled Configuration DefaultRoles differ from declared role identities')
    return tuple(map(len,declared))


def exclude_default_role_markers(source, target, documents, root, counts):
    marker=metadata_identifiers.value_type_id('MDObjectRef')
    verified=default_role_marker_counts(source,target,documents,root)
    for row,number in zip(counts,verified):
        if number:
            row[marker]-=number
    if any(verified) and counts[0][marker]!=counts[1][marker]:
        raise ValueError('Compiler changed undeclared configuration references: '+marker)


def references(index,record,body,image,xml,*,check_common_availability=True,native_feature_owners=None):
    """Known native references plus XML types; opaque links are not guessed."""
    oid=record['id'];facts=index.facts(oid);nodes=s.Parser(body.decode('utf-8-sig')).documents()
    values=compiled_graph.atoms(nodes)-{oid,*facts.features,*facts.generated}
    import native_streams
    kind=record['kind'];owners=native_streams.assets(index)
    streams=native_streams.owned_records(index,image,oid,owners)
    if streams:
        import external_dependencies
        values.update(external_dependencies.stream_references(kind,oid,body,streams,owners))
    result={}
    for value in values:
        owner=identity_owner(index,value)
        if owner is None and native_feature_owners:owner=native_feature_owners.get(value)
        if owner is not None and owner!=oid:result[owner]=0
    if kind=='CommonAttribute':
        for target,flag in common_attribute_references.roles(nodes).items():
            if target==oid:
                continue
            if target not in index.inventory and (index.context is None or target not in index.context):
                raise ValueError('Common attribute references an unknown metadata object: '+target)
            result[target]=flag
    if kind.endswith('Form') and oid+'.0' in streams:
        import common_form_attributes,form_attribute_types,form_reference_paths,metadata_type_sets,native_form_reader
        declared=form_attribute_types.required(xml,index)
        form=native_form_reader.bundle(streams[oid+'.0'])
        if check_common_availability:
            common_form_attributes.verify_xml_paths(xml,form,index)
            if kind=='CommonForm':
                import compiled_metadata
                compiled_metadata.verify_foreign_paths(xml,form,index)
        result.update((key,1) for key in form_reference_paths.Resolver(index).bound_links(form))
        result.update((key,1) for key in common_form_attributes.bound_links(form,index,check_availability=check_common_availability))
        native_types=metadata_type_references.type_ids(form)
        if metadata_type_sets.CONSTANTS_SET in declared:
            constants={key:item['name'] for key,item in index.inventory.items() if item['kind']=='Constant'}
            bindings=form_attribute_types.constant_bindings(xml,form,constants)
            for key in bindings:index.facts(key)
            result.update((key,1) for key in bindings)
        if metadata_type_sets.DYNAMIC_LIST in declared:
            result.update((key,1) for key in form_attribute_types.dynamic_table_bindings(xml,form,index.metadata_path))
        if metadata_type_sets.REPORT_OBJECT in declared:
            form_attribute_types.verify_report_attributes(xml,form)
        # Concrete generated types bind the stored owner. Only platform
        # groups need the separate feature-strength profile.
        strong_types=declared.difference(metadata_type_sets.profile()) | (declared & metadata_type_sets.strong_form_groups())
        result.update((key,1) for key in index.object_ids_required(strong_types) if key!=oid)
    else:
        declared=metadata_type_references.required(xml,index)
        native_types=metadata_type_references.type_ids(nodes)
    if not set(index.resolve_required(declared).values())<=native_types:
        raise ValueError('Compiled metadata lacks declared reference type UUIDs')
    for owner in index.object_ids_required(declared):
        if owner!=oid:result.setdefault(owner,0)
    for children in facts.children.values():
        for child in children:result[child]=1
    if facts.parent_id!=s.ZERO:result[facts.parent_id]=1
    return result


def check_explicit_type_ids(index,record,previous):
    """A raw ID supplied by the caller must not bypass named dependency binding."""
    from collections import Counter

    def explicit(row):
        if row is None:return Counter()
        return Counter(compiled_graph.identifier(node.text or '')
                       for node in row['node'].iter('{'+xml_namespaces.CORE+'}TypeId'))

    target=explicit(record)
    if not target:return
    for value in target-explicit(previous):
        if index.owner_for_generated(value) is None:
            raise ValueError('Unverified explicit metadata TypeId, supply the qualified type name: '+value)


def reconcile(request,change,body,image,previous=None,source_body=None,source_image=None):
    index=request['_compiled_types'];oid=change['object_id'];record=index.inventory[oid]
    if not record['kind'].endswith('Form'):
        original=request['_source_types'].inventory[oid] if source_body is not None else None
        check_explicit_type_ids(index,record,original)
    final=references(index,record,body,image,change['object_xml'],
                     native_feature_owners=request.get('_compiled_native_feature_owners'))
    exact=(common_attribute_references.roles(s.Parser(body.decode('utf-8-sig')).documents())
           if record['kind']=='CommonAttribute' else {})
    result=dict(previous or {})
    if source_body is not None:
        source=request['_source_types'];old=source.inventory[oid]
        validate_surviving_types(old,record)
        managed=references(source,old,source_body,source_image,configuration_export.object_xml(old),
                           check_common_availability=False,native_feature_owners=request.get('_source_native_feature_owners'))
        for owner,old_flag in managed.items():
            if owner not in final and result.get(owner) in (0,1):result.pop(owner)
            elif record['kind'].endswith('Form') and old_flag==1 and final.get(owner)==0:
                # The last strong use disappeared, e.g. only a button remains.
                result[owner]=0
    for owner,flag in final.items():
        if flag==1 or owner in exact:result[owner]=flag
        else:result.setdefault(owner,flag)
    if record['parent_id']!=s.ZERO:result[record['parent_id']]=1
    for children in index.facts(oid).children.values():
        for child in children:result[child]=1
    return [s.atom(len(result))]+[s.atom(owner) for owner in result]+[s.atom(flag) for flag in result.values()]


def verify_appearance_graph(oid,previous,final,replaced):
    """A retained template may change exactly its proven named style links."""
    expected={target:flag for target,flag in previous.items() if target not in replaced}
    expected.update(dict.fromkeys(replaced.values(),0))
    if any(previous.get(target)!=0 for target in replaced) or s.metadata_relations(final)!=expected:
        raise ValueError('Compiled appearance graph differs outside the verified style links: '+oid)
