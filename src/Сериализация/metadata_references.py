"""Resolve design-time values and form types from proven native identities."""
import metadata_context
import metadata_structure
import re
import uuid
import native_metadata as s
import resource_limits as limits
import metadata_identifiers as ids
import xml_qnames as values
import xml_namespaces
import native_predefined_reader
import repository_metadata

XR='http://v8.1c.ru/8.3/xcf/readable'
GUID=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',re.IGNORECASE)


def reference_name(reference):
    """Return (kind, owner name, value kind, item name) for a named value."""
    if reference == '':return None, None, 'empty', None
    parts = reference.split('.')
    if len(parts) not in (3, 4) or any(not re.fullmatch(r'[^\W\d]\w{0,79}', p, re.UNICODE) for p in parts):
        raise ValueError('Unsupported design-time reference: ' + reference)
    kind, name = parts[:2]
    if len(parts) == 4 and kind == 'Enum' and parts[2] == 'EnumValue':return kind, name, 'enum', parts[3]
    if len(parts) == 3 and parts[2] == 'EmptyRef':
        ids.class_id(kind)
        return kind, name, 'empty', None
    if len(parts) == 3 and kind in native_predefined_reader.FAMILIES:return kind, name, 'predefined', parts[2]
    raise ValueError('Unsupported design-time reference: ' + reference)


def named_value_nodes(root,scopes):
    for node in root.iter():
        kind=node.get(values.XSI+'type')
        if kind is not None and values.qname(kind,xml_namespaces.context(scopes,node))==(XR,'DesignTimeRef'):
            if len(node) or set(node.attrib)!={values.XSI+'type'}:raise ValueError('Invalid design-time reference value')
            ref=node.text or ''
            reference_name(ref)
            yield node,ref


def _named_value_document(xml):
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>limits.get('export_file_bytes') or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid reference XML')
    return xml_namespaces.parse(xml)


def required(xml):
    if xml is None:return set()
    return {ref for _,ref in named_value_nodes(*_named_value_document(xml))}


def project_matching_names(original,target,sites,resolve,*,attribute=None):
    """Project proven XML reference sites without rewriting unrelated bytes."""
    import xml_metadata_references

    before_root,before_scopes=_named_value_document(original.decode('utf-8-sig'))
    before=dict(sites(before_root,before_scopes))
    names=resolve(set(before.values()))
    if not names:
        return original,target
    previous=xml_metadata_references.replace_values(original,before_root,
        {node:names[ref] for node,ref in before.items() if ref in names},attribute=attribute)
    if original==target:
        return previous,previous
    root,scopes=_named_value_document(target.decode('utf-8-sig'))
    current=xml_metadata_references.replace_values(target,root,
        {node:names[ref] for node,ref in sites(root,scopes) if ref in names},attribute=attribute)
    return previous,current


def project_names(original,target,renamed,read_pairs):
    """Project typed values witnessed by a source record."""
    def resolve(references):
        matching=references & renamed.keys()
        if not matching:
            return {}
        native_pairs=set(read_pairs())
        return {ref:renamed[ref][0] for ref in matching if renamed[ref][1] in native_pairs}

    return project_matching_names(original,target,named_value_nodes,resolve)


def native_value_pair(node):
    """Recognize a native design-time reference pair without reading quoted strings."""
    if (len(node)==3 and all(isinstance(item,s.Atom) and not item.quoted for item in node)
            and s.val(node[0])=='0'):
        kind,value=(s.val(item).lower() for item in node[1:])
        if GUID.fullmatch(kind) and GUID.fullmatch(value):return kind,value
    return None


def form_choice_pair(node, choice_type):
    if not (len(node)==3 and isinstance(node[0],s.Atom) and s.val(node[0])=='#'
            and isinstance(node[1],s.Atom) and not node[1].quoted and s.val(node[1])==choice_type):
        return None
    value=node[2]
    if (not isinstance(value,list) or (len(value),s.val(value[0]) if value and isinstance(value[0],s.Atom) else None) not in ((6,'0'),(7,'1'))
            or value[0].quoted or not isinstance(value[1],s.Atom) or value[1].quoted or s.val(value[1]) not in ('0','1')):
        raise ValueError('Unsupported native form choice value')
    if s.val(value[1])!='0':return None
    if (not isinstance(value[2],list) or len(value[2])!=1 or not isinstance(value[2][0],s.Atom) or s.val(value[2][0])!='U'
            or any(not isinstance(item,s.Atom) or item.quoted for item in value[3:5])):
        raise ValueError('Invalid native form choice reference')
    return tuple(str(uuid.UUID(s.val(item))) for item in value[3:5])


def native_value_sites(documents,*,form=False):
    choice_type=ids.value_type_id('FormChoiceValue') if form else None
    pending=[documents]
    while pending:
        node=pending.pop()
        if not isinstance(node,list):continue
        pair=native_value_pair(node)
        if pair is not None and s.ZERO not in pair:
            yield pair,node[2]
        elif choice_type is not None:
            pair=form_choice_pair(node,choice_type)
            if pair is not None and s.ZERO not in pair:
                yield pair,node[2][4]
        pending.extend(node)


def native_value_pairs(documents,*,form=False):
    return (pair for pair,_ in native_value_sites(documents,form=form))


def form_value_pairs(raw):
    import native_form_reader

    return native_value_pairs(native_form_reader.bundle(raw),form=True)


def enum_values(declaration):
    from compiled_graph import identifier

    q='{'+xml_namespaces.MD+'}'
    return [(identifier(node.get('uuid')),node.findtext(q+'Properties/'+q+'Name'))
            for node in declaration.findall(q+'ChildObjects/'+q+'EnumValue')]


def verify_native_substitutions(before, after, redirects, *, form=False, types=None, module=None, command_edits=()):
    """Prove exact slot substitutions, optionally followed by a verified form BSL edit."""
    import native_collections

    text=before.decode('utf-8-sig')
    if form:
        import native_form_reader
        documents=native_form_reader.bundle(before)
    else:
        documents=s.Parser(text).documents()
    if command_edits and not form:
        raise ValueError('Command slot proof requires a managed form')
    edits=list(command_edits)
    if redirects:
        sites=[(pair,atom) for pair,atom in native_value_sites(documents,form=form) if pair in redirects]
        if {pair for pair,_ in sites}!=redirects.keys():
            raise ValueError('Native record lacks the original named value slots')
        edits.extend((atom.start,atom.end,redirects[pair]) for pair,atom in sites)
    type_edits=[]
    if types:
        from metadata_type_references import type_replacement_edits
        type_edits=type_replacement_edits(text,documents,types)
    if edits or type_edits:
        expected=native_collections.splice(before,text,edits+type_edits)
        if module is not None:
            from partial_form_files import verify_module_only

            if not form:raise ValueError('Embedded module proof requires a managed form')
            verify_module_only(expected,after,*module)
            return
        if expected==after:return
    if types:
        ordered=type_replacement_edits(text,documents,types,ordered=True)
        if native_collections.splice(before,text,edits+ordered)==after:
            return
    if command_edits:
        raise ValueError('Recompiled form differs beyond its verified command or metadata substitutions')
    raise ValueError('Recompiled native record changed outside verified value or TypeId slots')


def resource_value_pairs(codec, raw):
    if codec=='ManagedForm':
        return form_value_pairs(raw)
    if codec=='Flowchart':
        from native_resource_references import flowchart_links

        return (pair for pair in flowchart_links(raw)[1] if s.ZERO not in pair)
    raise ValueError('Unsupported native resource for named values: '+codec)


def resource_predefined_context(oid,kind,codec,stream,objects,image,platform,read):
    """Resolve named-value providers from native CF or CFE resource records."""
    if codec=='Predefined' and kind=='ChartOfAccounts':
        # A first predefined file can already have a provider in its owner body.
        account_predefined_context(oid,objects,image,platform,read)
    elif stream in image:
        if codec=='Predefined' and kind=='ChartOfCalculationTypes':
            calculation_predefined_context(oid,objects,image,read)
        elif codec in ('Flowchart','ManagedForm'):
            source_predefined_context(oid,objects,image,platform,read,resource=(codec,stream))


def account_predefined_context(oid, objects, image, platform, read):
    """Load only the predefined stream of the chart linked as subkonto provider."""
    owner = native_predefined_reader.account_dimension_owner(image[oid], oid, platform)
    if owner is None:
        return
    kind = 'ChartOfCharacteristicTypes'
    if owner not in objects or s.val(objects[owner][0][2]) != ids.class_id(kind):
        raise ValueError('Subkonto provider is absent from the source chart context')
    key = owner + native_predefined_reader.FAMILIES[kind][1]
    if key in repository_metadata.stream_versions(objects[owner][0]):
        read({key})


def calculation_predefined_context(oid, objects, image, read):
    """Fetch only the version-bound plans named by native Base and Leading rows."""
    kind='ChartOfCalculationTypes'
    suffix=native_predefined_reader.FAMILIES[kind][1]
    providers=native_predefined_reader.calculation_references(image[oid+suffix])-{oid}
    streams=set()
    for owner in providers & objects.keys():
        metadata=objects[owner][0]
        if s.val(metadata[2])==ids.class_id(kind) and owner+suffix in repository_metadata.stream_versions(metadata):
            streams.add(owner+suffix)
    if streams:read(streams)


def provider_reference_type(owner,kind,objects,body,platform):
    """Resolve the native reference type before the owner's XML is available."""
    import metadata_targets
    import native_references

    identity,=metadata_targets.index({owner:objects[owner]}).targets
    entry=native_references.Entry(identity,body,features(objects[owner][0]))
    runtime=metadata_structure.profile(kind)['runtime_name']
    return native_references.reference_type_id(entry,runtime,platform)


def source_predefined_context(oid,objects,image,platform,read,*,resource=None):
    """Read named-value support only for related owners with a matching Ref type."""
    labels=ids.class_labels()
    relations=s.metadata_relations(objects[oid][0][14])
    linked={owner for owner,flag in relations.items() if flag==0 or owner in image or resource is not None}
    candidates={}
    for owner in (linked | {oid}) & objects.keys():
        metadata=objects[owner][0]
        kind=metadata_structure.xml_name(labels.get(s.val(metadata[2]),''))
        if kind not in native_predefined_reader.FAMILIES:continue
        key=owner+native_predefined_reader.FAMILIES[kind][1]
        if key in repository_metadata.stream_versions(metadata):candidates[owner]=(kind,key)
    if not candidates:return
    if resource is None:
        references=native_value_pairs(s.Parser(image[oid].decode('utf-8-sig')).documents())
    else:
        codec,stream=resource
        try:
            references=list(resource_value_pairs(codec,image[stream]))
        except (ValueError,TypeError,IndexError,UnicodeError):
            # The compiler can still verify resource layouts beyond this native reader.
            return
    pairs={}
    for reference_type,value in references:
        pairs.setdefault(reference_type,set()).add(value)
    if not pairs:return
    matched={}
    markers=tuple(reference_type.encode('ascii') for reference_type in pairs)
    missing=candidates.keys()-image.keys()
    bodies=read(missing) if missing else {}
    for owner,(kind,key) in candidates.items():
        body=bodies[owner] if owner in bodies else image[owner]
        lower=body.lower()
        if not any(marker in lower for marker in markers):continue
        reference_type=provider_reference_type(owner,kind,objects,body,platform)
        if reference_type not in pairs:continue
        if reference_type in matched:raise ValueError('Predefined reference type has several native owners')
        matched[reference_type]=(kind,key)
    if not matched:return
    streams=read({key for _,key in matched.values()})
    for reference_type,(kind,key) in matched.items():
        if not pairs[reference_type]<=set(native_predefined_reader.read(streams[key],kind).values()):
            source='declaration' if resource is None else resource[0]
            raise ValueError('Source '+source+' references an unknown predefined item: '+key)


def add_enum(result,body,metadata):
    import metadata_targets
    identity=metadata_targets.index({s.val(metadata[1]):[metadata]}).targets[0]
    return add_enum_identity(result,body,identity,features(metadata))


def add_enum_identity(result,body,identity,feature_ids):
    """EnumRef uses generated type slot 1, not the enum's metadata object UUID."""
    a=s.val
    if (len(body)!=7 or a(body[0])!='1' or a(body[1][0])!='20' or identity.class_id!=ids.class_id('Enum')):raise ValueError('Unsupported reference Enum body or class')
    common=body[1][5][1];oid=str(uuid.UUID(a(common[1][2])));name=a(common[2])
    if oid!=identity.object_id or name!=identity.name:raise ValueError('Enum reference body/metadata identity mismatch')
    from native_inline import entries
    from native_object_profiles import layout as object_layout

    type_id=str(uuid.UUID(a(body[1][1])))
    layout=object_layout('Enum')
    values=entries(body,layout['structured_collections']['EnumValue'])
    generated={str(uuid.UUID(a(body[1][slot]))) for slot in layout['generated_slots']}
    if len(generated)!=len(layout['generated_slots']) or oid in generated:raise ValueError('Duplicate enum generated type UUID')
    names=set();value_ids=set()
    for item in values:
        common=item[0][1];value_id=str(uuid.UUID(a(common[1][2])));value_name=a(common[2])
        if not re.fullmatch(r'[^\W\d]\w{0,79}',value_name,re.UNICODE) or value_name.casefold() in names or value_id in value_ids or value_id not in feature_ids or value_id in generated or value_id==oid:raise ValueError('Invalid enum reference value/features')
        names.add(value_name.casefold());value_ids.add(value_id)
        key='Enum.'+name+'.EnumValue.'+value_name
        if key in result:raise ValueError('Ambiguous enum reference: '+key)
        result[key]=(type_id,value_id)
    if value_ids!=feature_ids:raise ValueError('Enum reference feature map differs from value collection')


def features(metadata):
    row=metadata[13]
    if int(s.val(row[0]))!=len(row)-1:raise ValueError('Invalid enum reference features')
    result={str(uuid.UUID(s.val(v))) for v in row[1:]}
    if len(result)!=len(row)-1:raise ValueError('Duplicate enum reference features')
    return result


def objects_for_xml(xml,request):
    refs=required(xml)
    if not refs:return refs,{}
    wanted={(ids.class_id(reference_name(ref)[0]),reference_name(ref)[1]) for ref in refs if ref};selected={}
    if not wanted:return refs,selected
    objects=metadata_context.context_objects(request['context'])
    for oid,docs in objects.items():
        m=docs[0]
        key=(s.val(m[2]),s.val(m[9]))
        if key in wanted:
            if key in selected:raise ValueError('Ambiguous reference owner in context: '+key[1])
            selected[key]=(oid,m)
    if set(selected)!=wanted:raise ValueError('Referenced object is missing from current context')
    return refs,selected


def plan(request):
    _,selected=objects_for_xml(request.get('xml'),request)
    import form_attribute_types
    _,types=form_attribute_types.objects_for_xml(request.get('xml'),request)
    selected_by_id={oid:m for oid,m in list(selected.values())+list(types.values())}
    return dict(objects=[dict(object_id=oid,name=s.val(m[9])) for oid,m in sorted(selected_by_id.items())])


def resolve_values(xml,request,storage=None):
    return resolve_named_values(required(xml),request,storage)


def resolve_named_values(refs,request,storage):
    if not refs:return {}
    if refs=={''}:return {'':(s.ZERO,s.ZERO)}
    import external_data,native_references
    source=native_references.catalog(request);result={};index=request.get('_compiled_types')
    if index is None:storage=external_data.version_index(storage)
    for name in {reference_name(ref)[1] for ref in refs if reference_name(ref)[2]=='enum'}:
        identity=source.select('Enum',name,label='Referenced enum');entry=source.load(identity,storage,label='Enum')
        body=s.Parser(entry.body.decode('utf-8-sig')).documents()
        if len(body)!=1:raise ValueError('Unsupported enum reference documents')
        add_enum_identity(result,body[0],identity,entry.features)
    types={};predefined={}
    for ref in refs:
        kind,name,category,item=reference_name(ref)
        if category=='enum':continue
        if kind is None:
            result[ref]=(s.ZERO,s.ZERO);continue
        identity=source.select(kind,name,label='Referenced value owner')
        oid=identity.object_id
        if oid not in types:
            if index is not None:
                type_id,owner=index.reference('cfg:'+kind+'Ref.'+name)
                if owner!=oid:raise ValueError('Compiled value owner differs from reference index')
            else:type_id=source.type_id(kind,name,storage=storage)
            types[oid]=type_id
        if category=='empty':value_id=s.ZERO
        else:
            if oid not in predefined:
                key=oid+native_predefined_reader.FAMILIES[kind][1]
                if index is not None:
                    raw=index.image.get(key)
                else:
                    if storage is None:raise ValueError('Predefined reference requires current version storage or compiled CF')
                    entry=source.source_files([identity],storage,label='Predefined reference',names={key})[oid]
                    raw=entry.files.get(key)
                if raw is None:raise ValueError('Referenced predefined stream is missing')
                predefined[oid]=native_predefined_reader.read(raw,kind)
            if item not in predefined[oid]:raise ValueError('Referenced predefined value is missing: '+ref)
            value_id=predefined[oid][item]
        result[ref]=(types[oid],value_id)
    if not refs<=result.keys():raise ValueError('Referenced enum value is missing')
    return {ref:result[ref] for ref in refs}


def resolve(xml,request,storage=None,*,verified_types=None):
    import external_data,form_attribute_types
    refs=required(xml)
    if refs-{''} and '_compiled_types' not in request:
        storage=external_data.version_index(storage)
    result=resolve_named_values(refs,request,storage)
    result.update(form_attribute_types.resolve(xml,request,storage,verified_types=verified_types))
    return result


def form_style_links(xml,reader,atoms):
    """Resolve typed UI values only when the compiled form actually refers to them."""
    from xml_metadata_references import read, replacement_names

    cls=ids.class_id('StyleItem')
    styles={row for row in reader.targets.targets if row.class_id==cls and row.object_id in atoms}
    if not styles:return set()
    references,_=read(xml)
    names=replacement_names(references,style_items=True)
    return {row.object_id for row in styles if 'StyleItem.'+row.name in names
            or (row.object_id,'NativeStyleItemReference') in references}


def form_relations(xml,request,parent,previous,raw=None,storage=None,*,target_raw=None,weak_owners=None,
                   old_weak_owners=(),form_id=None,source_xml=None):
    """Reconcile type and command dependencies while retaining opaque relations."""
    import form_attribute_types,native_references,metadata_type_references,metadata_type_sets
    import native_form_reader,compiled_graph,form_register_records,form_reference_paths,common_form_attributes
    from form_conditional_appearance import native_style_ids
    result=dict(previous);reader=native_references.catalog(request)
    names={reference_name(ref)[:2] for ref in required(xml) if ref}
    final={reader.select(*name,label='Referenced form type').object_id for name in names}
    refs=form_attribute_types.required(xml,request.get('_compiled_types'))
    if '_compiled_types' in request:
        final.update(request['_compiled_types'].object_ids_required(refs))
    else:
        final.update(metadata_type_references.required_object_ids(refs,reader,storage))
    constants_type=metadata_type_sets.profile()[metadata_type_sets.CONSTANTS_SET]
    dynamic_type=metadata_type_sets.profile()[metadata_type_sets.DYNAMIC_LIST]
    constant_class=ids.class_id('Constant')
    target_index=request.get('_compiled_types')
    indexed_form=target_raw is not None and bool(getattr(target_index,'inventory',{}))
    if indexed_form and form_id is not None and weak_owners is None:
        import command_name_projection

        path=target_index.inventory[form_id]['path'][:-4]+'/Ext/Form.xml'
        selectors=command_name_projection.selector_dependencies(request,path,xml,target_raw)
        weak_owners=set(selectors.values())-{form_id}
        if source_xml is not None and raw is not None:
            old=command_name_projection.selector_dependencies(request,path,source_xml,raw,source=True)
            old_weak_owners=set(old.values())-{form_id}
    weak_owners=set(weak_owners or ())
    document_form=indexed_form and target_index.inventory.get(parent,{}).get('kind')=='Document'
    target_form=None
    if indexed_form or common_form_attributes.records(target_index) or refs & {metadata_type_sets.CONSTANTS_SET,metadata_type_sets.DYNAMIC_LIST}:
        if target_raw is None:raise ValueError('Platform form attribute requires a compiled interface')
        target_form=native_form_reader.bundle(target_raw)
    if target_form is not None:
        final.update(common_form_attributes.bound_links(target_form,target_index))
    if indexed_form:
        if form_id in target_index.inventory and target_index.inventory[form_id]['kind']=='CommonForm':
            import compiled_metadata
            compiled_metadata.verify_foreign_paths(xml,target_form,target_index)
        final.update(form_reference_paths.Resolver(target_index).bound_links(target_form))
    if document_form:
        final.update(form_register_records.bound_links(target_form,target_index,parent))
    if metadata_type_sets.CONSTANTS_SET in refs:
        names={row.object_id:row.name for row in reader.targets.targets if row.class_id==constant_class}
        constants=form_attribute_types.constant_bindings(xml,target_form,names)
        if target_index is not None:
            for oid in constants:target_index.facts(oid)
        final.update(constants)
    if metadata_type_sets.DYNAMIC_LIST in refs:
        path_for=reader.targets.qualified if target_index is None else target_index.metadata_path
        final.update(form_attribute_types.dynamic_table_bindings(xml,target_form,path_for))
    target_atoms=set()
    if target_raw is not None:
        target_form = target_form or native_form_reader.bundle(target_raw)
        target_atoms=compiled_graph.atoms(target_form)|native_style_ids(target_form)
        for oid in form_style_links(xml,reader,target_atoms):
            result.setdefault(oid,0)
    if raw is not None:
        # The source index remains bound to source versions and includes
        # owners removed from the final declaration index.
        # Source type ownership needs UUIDs, not a particular UI/attribute
        # layout. The final compiled interface is validated independently.
        form=native_form_reader.bundle(raw)
        atoms=compiled_graph.atoms(form)|native_style_ids(form)
        groups={name for name,value in metadata_type_sets.profile().items() if value in atoms}
        if '_source_types' in request:
            index=request['_source_types']
            managed={index.owner_for_generated(value) for value in atoms}
            managed.update(index.object_ids_required(groups))
        else:
            source=native_references.Catalog(request);managed=set()
            for oid,flag in previous.items():
                if oid==parent or oid in final or flag!=1 or oid not in source.source:continue
                identity=next(row for row in source.targets.targets if row.object_id==oid)
                kind=ids.class_labels().get(identity.class_id)
                if kind not in metadata_type_references.reference_kinds():continue
                entry=source.load(identity,storage,label='Source form reference type')
                generated=native_references.known_generated_ids(entry,kind,request['platform'])
                if generated & atoms:managed.add(oid)
            managed.update(metadata_type_sets.dependencies(groups,source,storage))
        if constants_type in atoms:
            managed.update(oid for oid in atoms & previous.keys() & reader.source.keys()
                           if s.val(reader.source[oid][0][2])==constant_class)
        tables=set()
        if dynamic_type in atoms:
            tables.update(oid for _,oid in native_form_reader.dynamic_list_tables(form).values() if oid in reader.source)
        if document_form:
            tables.update(form_register_records.bound_links(form,request.get('_source_types'),parent))
        source_index=request.get('_source_types')
        common_ids=common_form_attributes.records(source_index).keys()&atoms
        tables.update(common_form_attributes.bound_links(form,source_index,check_availability=False,attributes=common_ids))
        if indexed_form and getattr(source_index,'inventory',{}):
            tables.update(form_reference_paths.Resolver(source_index).bound_links(form))
        managed.update(tables)
        if tables-final and target_raw is not None:
            final.update(tables & compiled_graph.atoms(target_form or native_form_reader.bundle(target_raw)))
        for oid in managed:
            if oid!=parent and oid not in final and result.get(oid)==1:result.pop(oid)
        if target_raw is not None:
            style_class=ids.class_id('StyleItem')
            for oid in (atoms & previous.keys() & reader.source.keys())-target_atoms:
                if s.val(reader.source[oid][0][2])==style_class:result.pop(oid,None)
    for oid in set(old_weak_owners)-weak_owners-target_atoms:
        if result.get(oid)==0:
            result.pop(oid)
    result[parent]=1
    for oid in sorted(final):
        if oid!=parent:result[oid]=1
    for oid in sorted(weak_owners):
        result.setdefault(oid,0)
    return [s.atom(len(result))]+[s.atom(key) for key in result]+[s.atom(flag) for flag in result.values()]


def main():
    from serializer_cli import run
    run(plan)


if __name__=='__main__':main()
