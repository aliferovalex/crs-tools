"""Repository contracts for externally compiled, graph-preserving changes.

The compiler owns application contents. Native readers prove identities,
features and dependencies for repository packet metadata.
"""
import copy
import hashlib
import re
from collections import Counter
from xml.etree import ElementTree as E

from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as s
from crs_tools.repository import repository_metadata
from crs_tools.compiler import export_xml
from crs_tools.changes.form_reference_paths import foreign_field_paths, require_native_paths
from crs_tools.changes import serialization_context
from crs_tools.metadata import native_streams
from crs_tools.metadata import native_features
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import metadata_type_references
from crs_tools.metadata.forms import native_form_reader
from crs_tools.changes import metadata_references
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata import native_object_reader
from crs_tools.changes import compiled_dependencies
from crs_tools.exports import object_view_context
from crs_tools.formats import xml_namespaces

OWNERS = {'Catalog', 'Document', 'DataProcessor', 'Report'}

Q = export_xml.Q
FORM = '{http://v8.1c.ru/8.3/xcf/logform}'


def validate_form_xml(text):
    """Check identities in the complete form, independently of control kinds."""
    root=E.fromstring(text)
    if root.tag!=FORM+'Form':raise ValueError('Expected complete managed Form.xml')
    groups=[(root.find(FORM+name),name) for name in ('ChildItems','Attributes','Commands','Parameters')]
    groups.extend((group,'Columns') for group in root.iter(FORM+'Columns'))
    groups.extend((group,'AdditionalColumns') for group in root.iter(FORM+'AdditionalColumns'))
    for group,collection in groups:
        if group is None:continue
        ids=set();names=set()
        nodes=(node for node in group.iter() if 'id' in node.attrib) if collection=='ChildItems' else iter(group)
        for node in nodes:
            if 'id' in node.attrib:
                key=node.get('id')
                if not key.isdecimal() or int(key)<=0 or int(key) in ids:raise ValueError('Duplicate or invalid compiled control ID in '+collection)
                ids.add(int(key))
            if 'name' in node.attrib:
                key=node.get('name').casefold()
                if not key or key in names:raise ValueError('Duplicate compiled name in '+collection)
                names.add(key)
    return root


def validate_xml(change):
    kind = change['kind']
    if kind in OWNERS:
        change['_owner_contract']=True
    if kind.endswith('Form'):
        target = change['form_xml']
        validate_form_xml(target)
        change['_form_interface'] = target


def guid_counts(node):
    result = Counter()
    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif not value.quoted and re.fullmatch('[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', s.val(value)):
            key = s.val(value).lower()
            if key != s.ZERO:
                result[key] += 1
    walk(node)
    return result


def validate_graph(frame, oid, objects, *, allow_bound_dependency=False):
    saved, current = frame.saved[0], frame.metadata
    if s.render(saved[12]) != '{0}' and sorted(metadata_context.children(saved)) != sorted(metadata_context.children(current)):
        raise ValueError('Compiled source child map differs from context')
    for row in (saved, current):
        features = row[13]
        if int(s.val(features[0])) != len(features) - 1 or len({s.val(v) for v in features[1:]}) != len(features) - 1:
            raise ValueError('Invalid compiled source feature map')
    if ({s.val(v) for v in saved[13][1:]} != {s.val(v) for v in current[13][1:]}
            or s.metadata_relations(saved[14]) != s.metadata_relations(current[14])):
        raise ValueError('Compiled source features or relations differ from context')
    parent = s.val(current[3])
    relations = s.metadata_relations(current[14])
    root=parent==s.ZERO and s.val(current[2])==native_configuration_reader.ROOT_CLASS
    if not root and (parent not in objects or relations.get(parent)!=1):
        raise ValueError('Invalid compiled source owner relation')
    owner=s.val(current[4])
    if owner!=s.ZERO:
        if (not allow_bound_dependency or root
                or (oid,s.val(current[2])) not in metadata_context.children(objects[parent][0])):
            raise ValueError('Invalid compiled source owner relation')
        s.guid(owner)
    for child, cls in metadata_context.children(current):
        if child not in objects or s.val(objects[child][0][2]) != cls or s.val(objects[child][0][3]) != oid:
            raise ValueError('Invalid compiled source child identity')


def verify_update_owner(frame, oid, objects, root, platform, read_parent, *, include_extension=False):
    """Prove a retained repository owner against the source parent body."""
    m=frame.metadata
    owner=s.val(m[4])
    if owner not in (s.ZERO,root):
        raise ValueError('Unsupported repository owner for metadata update')
    validate_graph(frame,oid,objects,allow_bound_dependency=owner!=s.ZERO)
    if owner==s.ZERO:return
    parent=s.val(m[3])
    kind=metadata_identifiers.class_labels().get(s.val(objects[parent][0][2]))
    body=read_parent(parent)
    if kind is None or body is None:
        raise ValueError('Missing native parent for root-owned update')
    plan=object_view_context.plan(body,parent,kind,platform,include_extension=include_extension)
    if not any(row['class_id']==s.val(m[2]) and oid in row['ids'] for row in plan['collections']):
        raise ValueError('Root-owned object is absent from its native parent collection')


def verify_retained_binding(oid, original, projected, *, target_name=None, target_position=None):
    final=projected[oid][0]
    cls,parent=s.val(original[2]),s.val(original[3])
    name=s.val(original[9]) if target_name is None else target_name
    position=int(s.val(original[10])) if target_position is None else target_position
    if (any(s.val(original[slot])!=s.val(final[slot]) for slot in (1,2,3,4))
            or s.val(final[9])!=name or int(s.val(final[10]))!=position
            or parent not in projected or (oid,cls) not in metadata_context.children(projected[parent][0])):
        raise ValueError('Root-owned update changed its native identity or parent registration')


def verify_deleted_binding(oid, original, projected, changed, removed):
    """A retained parent must carry the removal in its own packet record."""
    parent=s.val(original[3])
    if parent in removed:return
    if (parent not in changed or parent not in projected
            or any(child==oid for child,_ in metadata_context.children(projected[parent][0]))):
        raise ValueError('Root-owned deletion requires the updated parent collection in the packet')


def verify_child_delta(source, target, removed, added, moved=()):
    """Keep surviving class membership and order when binding planned edits."""
    expected={cls:tuple(oid for oid in group if oid not in removed) for cls,group in source.items()}
    retained={cls:tuple(oid for oid in group if oid not in added) for cls,group in target.items()}
    source_ids={oid for group in source.values() for oid in group}
    target_ids={oid for group in target.values() for oid in group}
    if (target_ids-source_ids!=set(added)
            or {cls:set(group) for cls,group in expected.items() if group}!={cls:set(group) for cls,group in retained.items() if group}
            or any(tuple(oid for oid in group if oid not in moved)
                   !=tuple(oid for oid in retained.get(cls,()) if oid not in moved) for cls,group in expected.items())):
        raise ValueError('Root-owned collection changed outside the verified plan')


def project_renames(objects, records, source_descriptors, *, include_descendants=False):
    """Compute native paths from verified source names and target declarations."""
    result=dict(objects);changed=set();done={}
    def source_descriptor(oid):
        return source_descriptors.get(oid,s.val(objects[oid][0][15]))
    def descriptor(oid,seen=()):
        if oid in done:return done[oid]
        if oid in seen:raise ValueError('Cyclic renamed protocol ownership')
        m=objects[oid][0];parent=s.val(m[3]);old_name=s.val(m[9]);name=records.get(oid,{}).get('name',old_name)
        old_value=value=source_descriptor(oid)
        if value:
            if parent!=s.ZERO and s.val(objects[parent][0][2])!=native_configuration_reader.ROOT_CLASS:
                before=source_descriptor(parent);after=descriptor(parent,seen+(oid,))
                if before!=after:
                    suffix = s.val(m[2])+'.'+old_name
                    if value not in (before+suffix, before+'.'+suffix):
                        raise ValueError('Unrecognized source descriptor prefix for renamed owner: '+oid)
                    value=after+value[len(before):]
            if name!=old_name:
                if not old_name or value.rpartition('.')[2]!=old_name:
                    raise ValueError('Unrecognized source descriptor for renamed object: '+oid)
                value=value[:-len(old_name)]+name
        done[oid]=value
        if oid in records or include_descendants and value!=old_value:
            header=list(m);header[9]=s.atom(name,True);header[15]=s.atom(value,True)
            result[oid]=[header,*objects[oid][1:]]
            if name!=old_name or value!=old_value:changed.add(oid)
        return value
    for oid in (objects if include_descendants else records):
        if oid in objects:descriptor(oid)
    return result,changed


def apply_projected_identity(header, target):
    """Apply name and path together after stream assembly has restored source fields."""
    if any(s.val(header[i]) != s.val(target[i]) for i in (1, 2, 3, 4)):
        raise ValueError('Projected object identity differs from packet header: '+s.val(header[1]))
    header[9], header[15] = copy.deepcopy((target[9], target[15]))


def implicit_owner_forms(candidates, objects, projected, changed, source_descriptors):
    """Select unchanged forms whose native path follows their renamed owner."""
    classes = metadata_identifiers.class_labels()
    supported_owners = {'DocumentForm': 'Document', 'CatalogForm': 'Catalog'}
    retained = {}
    for oid in candidates:
        old, new = objects[oid][0], projected[oid][0]
        cls, parent, name = (s.val(old[key]) for key in (2, 3, 9))
        expected_owner = supported_owners.get(classes.get(cls))
        if expected_owner is None or parent not in changed:
            continue
        old_owner, new_owner = objects[parent][0], projected[parent][0]
        owner_cls, old_name, new_name = s.val(old_owner[2]), s.val(old_owner[9]), s.val(new_owner[9])
        if classes.get(owner_cls) != expected_owner or old_name == new_name:
            continue
        if [s.val(node) for node in old_owner[1:5]] != [s.val(node) for node in new_owner[1:5]]:
            continue
        old_prefix, new_prefix = f'{owner_cls}.{old_name}', f'{owner_cls}.{new_name}'
        suffix = f'.{cls}.{name}'
        if (source_descriptors.get(parent,s.val(old_owner[15])) != old_prefix or s.val(new_owner[15]) != new_prefix
                or source_descriptors.get(oid,s.val(old[15])) != old_prefix+suffix or s.val(new[15]) != new_prefix+suffix):
            continue
        old_members = metadata_context.child_groups(old_owner).get(cls, ())
        new_members = metadata_context.child_groups(new_owner).get(cls, ())
        if oid not in old_members or old_members != new_members:
            continue
        streams = repository_metadata.stream_versions(old)
        if native_streams.roles('Form', oid, streams).get(oid+'.0') != 'managed-form':
            continue
        if (any(s.val(old[key]) != s.val(new[key]) for key in (1, 2, 3, 4, 9, 10))
                or metadata_context.child_groups(old) != metadata_context.child_groups(new)
                or {s.val(node) for node in old[13][1:]} != {s.val(node) for node in new[13][1:]}
                or s.metadata_relations(old[14]) != s.metadata_relations(new[14])):
            continue
        retained[oid] = expected_owner
    return retained


def implicit_form_report(forms):
    groups = {}
    for oid, owner in sorted(forms.items()):
        groups.setdefault('implicit_'+owner.lower()+'_form_ids', []).append(oid)
    return groups


def implicit_form_proof(header, descriptor, body):
    """Prove the new service path and the retained native record."""
    versions = repository_metadata.stream_versions(header)
    return dict(id=s.val(header[1]), class_id=s.val(header[2]), parent_id=s.val(header[3]),
                owner_id=s.val(header[4]), metadata_name=s.val(header[9]), descriptor=descriptor,
                position=int(s.val(header[10])), own_version=int(s.val(header[6])),
                body_sha256=hashlib.sha256(body).hexdigest(),
                streams=[dict(name=name, version=version)
                         for name, version in sorted(versions.items())])


def reconcile_owner(request, change, objects, source, target, docs):
    """Read native feature/type identities; no XML-to-native writer is used."""
    kind = change['kind']; oid = change['object_id']
    layout = native_object_profiles.layout(kind, request['platform'])
    from crs_tools.metadata import metadata_structure
    source_children=native_object_reader.stored_collections(source,kind)
    target_children=native_object_reader.stored_collections(target,kind)
    expected_children={cls:set(children)-set(change.get('_removed_children',{})) for cls,children in source_children.items()}
    for child,row in change.get('_new_children',{}).items():
        cls=next(v['item_class_id'] for v in metadata_structure.profile(kind)['collections'] if row['kind'] in (v['runtime_item_kind'],v['item_type']))
        expected_children.setdefault(cls,set()).add(child)
    if {cls:values for cls,values in expected_children.items() if values}!={cls:set(values) for cls,values in target_children.items() if values}:
        raise ValueError('Compiler changed undeclared stored child identities')
    source_features = native_features.features(source[0], layout)
    target_features = native_features.features(target[0], layout)
    current = {s.val(v) for v in docs[0][13][1:]}
    if set(source_features) != current:
        raise ValueError('Source native features differ from repository metadata')
    final_xml=E.fromstring(change['object_xml'])[0]
    declared={s.guid(node.get('uuid')) for node in final_xml.iter() if 'uuid' in node.attrib}-{oid}
    if set(target_features)!=declared:raise ValueError('Compiled native features differ from complete XML identities')
    taken=set(objects)
    for row in objects.values():taken.update(s.val(v) for v in row[0][13][1:])
    taken.update(guid_counts(source))
    if (set(target_features)-current)&taken:raise ValueError('New feature UUID collides with an existing identity')
    slots = layout.get('generated_slots', [])
    legacy = None
    if kind == 'Constant':
        from crs_tools.metadata.native_constant import legacy_parts

        legacy = legacy_parts(source[0], oid)
    expected_generated = legacy[-1] if legacy is not None else tuple(s.render(source[0][1][slot]) for slot in slots)
    if tuple(s.render(target[0][1][slot]) for slot in slots) != expected_generated:
        raise ValueError('Compiler changed generated type identity')
    expected_types = set(metadata_type_references.resolve(change['object_xml'], request).values())
    if metadata_type_references.type_ids(target) != expected_types:
        raise ValueError('Compiled reference type IDs differ from current definitions')
    relations = metadata_type_references.reconcile(request, source[0], target[0], layout,
                s.metadata_relations(docs[0][14]), oid, change['object_xml'], expected_generated)
    identities=guid_counts(target)
    for child in change.get('_removed_children',{}):
        if child not in identities:relations.pop(child,None)
    for child in change.get('_new_children',{}):relations[child]=1
    docs[0][13] = [s.atom(len(target_features))] + [s.atom(key) for key in target_features]
    docs[0][14] = [s.atom(len(relations))] + [s.atom(key) for key in relations] + [s.atom(value) for value in relations.values()]


def validate_form_paths(xml, owner, kind, *, index=None, parent=None, native_form=None):
    """Return the declared name and native type of the verified main binding."""
    root,scopes = xml_namespaces.parse(xml)
    main = [node for node in root.findall(FORM + 'Attributes/' + FORM + 'Attribute') if node.findtext(FORM + 'MainAttribute') == 'true']
    if len(main)>1:raise ValueError('Compiled form has multiple main attributes')
    if not main:return None
    alias = main[0].get('name')
    declaration = main[0].find(FORM + 'Type')
    from crs_tools.changes import form_attribute_types
    from crs_tools.changes import common_form_attributes
    from crs_tools.metadata import metadata_type_sets
    standalone=form_attribute_types.standalone_type(declaration,scopes)
    if standalone is not None:
        return standalone,metadata_type_sets.profile()[standalone]
    builtin = form_attribute_types.builtin_main_type(declaration,scopes)
    if builtin is not None:
        return None,builtin
    key = form_attribute_types.single_reference_type(declaration,scopes)
    if key is not None and index is not None and parent is not None:
        type_id, type_owner = index.reference(key)
        if type_owner != parent:
            common=common_form_attributes.declared_bindings(root,main[0],None,index,type_owner)
            common_form_attributes.verify(common,native_form,type_id)
            if type_owner in getattr(index,'inventory',{}):
                needed=foreign_field_paths(root,main[0],index,type_owner,key)
                require_native_paths(needed,native_form,type_id)
            return key,type_id
    paths = native_form_reader.object_paths(owner, kind)
    if key not in paths.main_types:raise ValueError('Compiled main attribute type differs from its owner')
    local_columns = form_attribute_types.local_column_paths(main[0], paths)
    common=common_form_attributes.declared_bindings(root,main[0],paths,index,parent)
    common_form_attributes.verify(common,native_form,paths.main_types[key])
    required_bindings=set()
    resolver=None
    indexed_columns=None
    movement_paths = set()
    if kind=='Document':
        from crs_tools.metadata.forms import form_register_records
        movement_paths = form_register_records.declared_paths(root, main[0])
        if movement_paths:
            movement_links = form_register_records.declared_links(movement_paths,owner,index)
            if native_form is not None and not movement_links<=form_register_records.native_links(native_form,paths.main_types[key]):
                raise ValueError('Compiled form is missing a declared native document movement')
    for node in root.iter(FORM + 'DataPath'):
        value = node.text or ''
        if value == alias:continue
        if not value.startswith(alias + '.'):
            continue  # Local attributes and parameters are verified by the complete ibcmd round trip.
        path='Object'+value[len(alias):]
        if value in local_columns or value in movement_paths or value in common or paths.resolves(path):
            continue
        if resolver is None:
            from crs_tools.changes import form_reference_paths
            resolver=form_reference_paths.Resolver(index)
        if '[' in path and indexed_columns is None:
            indexed_columns=form_attribute_types.additional_column_bindings(main[0],paths)
        binding=resolver.named_binding(paths,path,parent,columns=indexed_columns)
        if binding:
            required_bindings.add(binding.components)
            continue
        raise ValueError('Compiled form references an unavailable final DataPath: ' + value)
    require_native_paths(required_bindings,native_form,paths.main_types[key])
    return key,paths.main_types[key]


def validate_form_interface(xml,owner,kind,raw,request,*,parent=None):
    """Prove main ownership and declared references in a compiled whole form."""
    validate_form_xml(xml)
    form=native_form_reader.interface(raw)
    expected_main=validate_form_paths(xml,owner,kind,index=request.get('_compiled_types'),parent=parent,native_form=form)
    entries=[v for v in native_form_reader.attribute_entries(form) if s.val(v[10])=='1']
    if expected_main is None:
        if entries:raise ValueError('Compiled native form has an undeclared main attribute')
    else:
        pattern=entries[0][5] if len(entries)==1 else None
        _,type_id=expected_main
        if type_id=='S':
            matches=native_form_reader.scalar_type(pattern)=='S' and s.val(pattern[0])=='Pattern'
        else:
            matches=pattern is not None and s.render(pattern)=='{"Pattern",{"#",'+type_id+'}}'
        if not matches:raise ValueError('Compiled native main type differs from its XML declaration')
    storage=serialization_context.storage(request,'Oversized form storage') if serialization_context.has_storage(request) else None
    if expected_main and expected_main[0] is not None and '_compiled_types' not in request:
        type_name,type_id=expected_main
        values=metadata_references.resolve(xml,request,storage,verified_types={type_name:type_id})
    else:
        values=metadata_references.resolve(xml,request,storage)
    from crs_tools.changes import form_attribute_types
    from crs_tools.metadata import metadata_type_sets
    if metadata_type_sets.REPORT_OBJECT in values:
        form_attribute_types.verify_report_attributes(xml,form)
    expected=set()
    for value in values.values():expected.update(value if isinstance(value,tuple) else (value,))
    expected.discard(s.ZERO)
    if not expected<=set(guid_counts(form)):
        raise ValueError('Compiled form is missing declared native reference identities')


def retained_form_context(request,kind,stream,relations,parent,before,after):
    """Prove that a retained native layout still sees the same declarations."""
    from crs_tools.changes import external_dependencies

    source,target=request['_source_types'],request['_compiled_types']
    identities=external_dependencies.stream_ids(kind,b'',before[stream])|relations.keys()

    def owner(index,identity):
        if identity in index.inventory:return identity
        return index.owners.get(identity) or index.feature_owners.get(identity)

    owners={parent}
    for identity in identities:
        original=owner(source,identity)
        if owner(target,identity)!=original:return False
        if original is not None:owners.add(original)
    return all(before.get(key) is not None and before[key]==after.get(key) for key in owners)


def content(request, change, objects, before, after, *, form_module_edit=None):
    oid = change['object_id']
    platform = request['platform']
    frame = serialization_context.complete_frame(request, oid, objects)
    serialization_context.complete_original(request, oid, frame.metadata)
    m=frame.metadata
    if s.val(m[4])==s.ZERO:
        validate_graph(frame,oid,objects)
    else:
        verify_update_owner(frame,oid,objects,request.get('_repository_root'),request['platform'],before.get)
        cls,parent,name=s.val(m[2]),s.val(m[3]),s.val(m[9])
        source_types=request['_source_types']
        source_facts=source_types.facts(oid)
        target_types=request['_compiled_types']
        target_facts=target_types.facts(oid)
        if (source_facts.class_id,source_facts.parent_id,source_facts.name)!=(cls,parent,name):
            raise ValueError('Compiled source identity differs from repository metadata')
        if (target_facts.class_id,target_facts.parent_id,target_facts.name)!=(cls,parent,change['_record']['name']):
            raise ValueError('Root-owned update changed its compiled identity')
        source_children=source_types.facts(parent).children.get(cls,())
        target_children=target_types.facts(parent).children.get(cls,())
        if oid not in source_children or oid not in target_children:
            raise ValueError('Root-owned update changed its native parent registration')
        target_position=target_children.index(oid)
        if source_children.index(oid)!=target_position:
            if change.get('_position')!=target_position:
                raise ValueError('Root-owned planned position differs from the native target ordinal')
        verify_child_delta(source_facts.children,target_facts.children,
                           change.get('_removed_children',{}),change.get('_new_children',{}),request.get('_position_changes',()))
    if change.get('_position_only'):
        parent=s.val(m[3]);cls=s.val(m[2]);position=change['_position']
        children=request['_compiled_types'].facts(parent).children.get(cls,())
        if not 0<=position<len(children) or children[position]!=oid:
            raise ValueError('Stored position differs from compiled parent order')
        names=native_streams.select(m,before.keys()|after.keys())
        if before[oid]!=after[oid] or any(before.get(name)!=after.get(name) for name in names):
            raise ValueError('Position-only stored object has content changes')
        return native_content.compiled_stream_changes(copy.deepcopy(frame.docs),frame.saved,after[oid],oid,before,after,names,platform=platform)
    source = s.Parser(before[oid].decode('utf-8-sig')).documents()
    target = s.Parser(after[oid].decode('utf-8-sig')).documents()
    if '_compiled_types' in request and change['kind']!='Configuration' and not change['kind'].endswith('Form'):
        old=request['_source_types'].facts(oid);new=request['_compiled_types'].facts(oid)
        if (old.class_id,old.parent_id,old.name)!=(s.val(frame.metadata[2]),s.val(frame.metadata[3]),s.val(frame.metadata[9])):
            raise ValueError('Compiled source identity differs from repository metadata')
        if set(old.features)!={s.val(value) for value in frame.metadata[13][1:]}:raise ValueError('Compiled source features differ from repository metadata')
        taken=set(objects)|set(request['_source_types'].feature_owners)|set(request['_source_types'].owners)|set(guid_counts(source))
        if (set(new.features)-set(old.features)) & taken:raise ValueError('New metadata feature collides with a source identity')
        docs=copy.deepcopy(frame.docs)
        docs[0][13]=[s.atom(len(new.features))]+[s.atom(value) for value in new.features]
        docs[0][14]=compiled_dependencies.reconcile(request,change,after[oid],after,s.metadata_relations(frame.metadata[14]),before[oid],before)
        names=native_streams.select(docs[0],before.keys()|after.keys())|native_streams.select(frame.metadata,before.keys()|after.keys())
        return native_content.compiled_stream_changes(docs,frame.saved,after[oid],oid,before,after,names,platform=platform)
    if change['kind']=='Configuration':
        old=native_configuration_reader.contained_objects(source,oid,request['platform'])
        new=native_configuration_reader.contained_objects(target,oid,request['platform'])
        if old!=new or set(old.values())!={s.val(v) for v in frame.metadata[13][1:]}:
            raise ValueError('Compiler changed configuration feature identities')
        if '_compiled_types' in request:
            collections=[request['_source_types'].facts(oid).children,request['_compiled_types'].facts(oid).children]
            # A previously unknown class can be inferred only on the nonempty
            # side. Prove its empty native row on the other side as well.
            classes=set().union(*(groups.keys() for groups in collections))
            collections=[native_object_reader.stored_collections(body,'Configuration',classes) for body in (source,target)]
        else:collections=[native_configuration_reader.stored_collections(body,oid,request['platform']) for body in (source,target)]
        expected={key:s.val(row[0][2]) for key,row in objects.items() if s.val(row[0][3])==oid}
        for index,groups in enumerate(collections):
            actual={child:cls for cls,children in groups.items() for child in children}
            wanted={child:cls for child,cls in expected.items() if index==0 or child not in change.get('_removed_children',{})}
            if index:
                from crs_tools.metadata import metadata_structure
                if '_compiled_types' in request:
                    wanted.update({child:bound_class_id(row,request['_compiled_types'].inventory) for child,row in change.get('_new_children',{}).items()})
                else:wanted.update({child:metadata_structure.profile(row['kind'])['class_id'] for child,row in change.get('_new_children',{}).items()})
            if actual!=wanted:raise ValueError('Compiled configuration collections differ from repository identities')
        counts=[guid_counts(body) for body in (source,target)]
        counts=[compiled_dependencies.without_collections(row,groups) for row,groups in zip(counts,collections)]
        if '_compiled_types' in request:
            compiled_dependencies.exclude_default_role_markers(
                request['_source_types'],request['_compiled_types'],(source,target),oid,counts)
            compiled_dependencies.validate_reference_changes(request['_source_types'], request['_compiled_types'], +counts[0], +counts[1], oid)
            docs=copy.deepcopy(frame.docs)
            docs[0][14]=compiled_dependencies.reconcile(request,change,after[oid],after,
                s.metadata_relations(frame.metadata[14]),before[oid],before)
            return native_content.compiled_stream_changes(docs,frame.saved,after[oid],oid,before,after,
                native_streams.select(docs[0],before.keys()|after.keys()),platform=platform)
        for row in counts:
            for child in change.get('_removed_children',{}):row.pop(child,None)
        if +counts[0]!=+counts[1]:raise ValueError('Compiler changed undeclared configuration references')
        docs=copy.deepcopy(frame.docs);relations=s.metadata_relations(docs[0][14]);identities=guid_counts(target)
        for child in change.get('_removed_children',{}):
            if child not in identities:relations.pop(child,None)
        for child in change.get('_new_children',{}):relations[child]=1
        docs[0][14]=[s.atom(len(relations))]+[s.atom(key) for key in relations]+[s.atom(value) for value in relations.values()]
        return native_content.compiled_stream_changes(docs,frame.saved,after[oid],oid,before,after,
                native_streams.select(docs[0],before.keys()|after.keys()),platform=platform)
    if '_owner_contract' not in change and guid_counts(source) != guid_counts(target):
        raise ValueError('Compiler changed definition UUIDs or native references: ' + oid)
    features = {s.val(v) for v in frame.metadata[13][1:]}
    if not features <= set(guid_counts(source)) or oid not in guid_counts(source):
        raise ValueError('Compiled definition does not contain its declared identities')
    docs = copy.deepcopy(frame.docs)
    if change['kind'] in OWNERS:
        if '_owner_contract' in change:reconcile_owner(request, change, objects, source, target, docs)
        names=native_streams.select(docs[0],before.keys()|after.keys())|native_streams.select(frame.metadata,before.keys()|after.keys())
        return native_content.compiled_stream_changes(docs,frame.saved,after[oid],oid,before,after,names,platform=platform)
    name = oid + '.0'
    expected = repository_metadata.stream_versions(frame.metadata)
    if name not in expected or name not in before or name not in after:
        raise ValueError('Compiled form is missing its source or target interface stream')
    parent = s.val(frame.metadata[3]); kind = 'CommonForm' if change['kind']=='CommonForm' else change['kind'][:-4]
    relations=s.metadata_relations(docs[0][14])
    preserve_relations=False
    if form_module_edit is not None:
        path,module=form_module_edit
        native_content.verify_module_only(before[name],after[name],path,module)
        preserve_relations=(before[oid]==after[oid]
                            and retained_form_context(request,change['kind'],name,relations,parent,before,after))
    if not preserve_relations:
        owner = s.Parser(after[parent].decode('utf-8-sig')).documents()[0]
        xml = change.get('_form_interface', change.get('form_xml'))
        validate_form_interface(xml,owner,kind,after[name],request,parent=parent)
        storage = serialization_context.storage(request,'Oversized form storage')
        source_xml=None
        if '_xml_inputs' in request:
            _,source_files,source_inventory,_=request['_xml_inputs'][0]
            record=source_inventory[oid]
            if record['path'][:-4]+'/Ext/Form.xml' in source_files:
                source_xml=export_xml.form_xml(record,source_files)
        docs[0][14] = metadata_references.form_relations(xml,request,parent,relations,before[name],storage,
            target_raw=after[name],form_id=oid,source_xml=source_xml)
    names={key for key in before.keys()|after.keys() if key.startswith(oid+'.')}
    return native_content.compiled_stream_changes(docs,frame.saved,after[oid],oid,before,after,names,platform=platform)


def topology(node):
    """The local overlay stage preserves identities and structural ownership."""
    identities={};stored={};generated=[];contained=[]
    def visit(element,parent):
        owner=element.get('uuid')
        if owner:
            if owner in identities:raise ValueError('Duplicate partial XML metadata UUID')
            identities[owner]=(element.tag,parent,element.findtext(Q+'Properties/'+Q+'Name'));parent=owner
        local=element.tag.rsplit('}',1)[-1]
        if local=='ChildObjects':
            for child in element:
                if 'uuid' not in child.attrib:
                    stored.setdefault((parent,child.tag),[]).append(child.text or '')
        if element.tag=='{http://v8.1c.ru/8.3/xcf/readable}GeneratedType':
            generated.append((parent,tuple(sorted(element.attrib.items())),element.findtext('{http://v8.1c.ru/8.3/xcf/readable}TypeId'),element.findtext('{http://v8.1c.ru/8.3/xcf/readable}ValueId')))
        if element.tag=='{http://v8.1c.ru/8.3/xcf/readable}ContainedObject':
            contained.append(tuple((child.tag,child.text or '') for child in element))
        for child in element:visit(child,parent)
    visit(node,None)
    return identities,sorted((parent,tag,tuple(names)) for (parent,tag),names in stored.items()),sorted(generated),sorted(contained)


def inline_changes(source,target,*,allow_stored=False,allow_rename=False):
    """Permit inline edits, preserving stored owners, classes and type roles.

    These declarations are checked again against compiled bytes when binding
    the packet. No application data is written or inferred from sparse files.
    """
    a,b=topology(source),topology(target);oid=source.get('uuid')
    if (not oid or target.get('uuid')!=oid or a[0].get(oid)[:2]!=b[0].get(oid)[:2]
            or (not allow_rename and a[0].get(oid)!=b[0].get(oid))
            or (not allow_stored and a[1]!=b[1]) or a[3]!=b[3]):
        raise ValueError('Partial structural changes to stored owners need identity/graph preparation')
    for key in a[0].keys()&b[0].keys():
        if a[0][key][:2]!=b[0][key][:2]:raise ValueError('Partial inline metadata cannot change class or parent')
    surviving=a[0].keys()&b[0].keys()
    def types(rows):
        result={}
        for owner,attrs,type_id,value_id in rows:
            if owner not in surviving:continue
            attributes=dict(attrs)
            if (allow_rename and a[0][oid][2]!=b[0][oid][2]) or owner!=oid and a[0][owner][2]!=b[0][owner][2]:attributes.pop('name',None)
            result.setdefault(owner,[]).append((tuple(sorted(attributes.items())),type_id,value_id))
        return {key:sorted(values) for key,values in result.items()}
    if types(a[2])!=types(b[2]):raise ValueError('Partial inline changes cannot alter surviving generated identities or roles')
    return dict(added=sorted(b[0].keys()-a[0].keys()),removed=sorted(a[0].keys()-b[0].keys()),
                renamed=sorted(key for key in surviving if a[0][key][2]!=b[0][key][2]))
