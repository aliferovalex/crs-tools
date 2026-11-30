"""Resolve design-time values and form types from proven native identities."""
import metadata_context
import re
import uuid
import native_metadata as s
import metadata_identifiers as ids
import xml_qnames as values
import xml_namespaces
import native_predefined_reader

XR='http://v8.1c.ru/8.3/xcf/readable'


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


def required(xml):
    if xml is None:return set()
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>s.MAX_BYTES or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid reference XML')
    root,scopes=xml_namespaces.parse(xml);result=set()
    for node in root.iter():
        kind=node.get(values.XSI+'type')
        if kind is not None and values.qname(kind,xml_namespaces.context(scopes,node))==(XR,'DesignTimeRef'):
            if len(node) or set(node.attrib)!={values.XSI+'type'}:raise ValueError('Invalid design-time reference value')
            ref=node.text or '';reference_name(ref);result.add(ref)
    return result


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
    type_id=str(uuid.UUID(a(body[1][1])));row=body[6]
    # This group UUID is part of the verified enum layout, not a repository ID.
    from pathlib import Path
    import json
    layout=json.loads(Path(__file__).with_name('enum_layout_851.json').read_text(encoding='utf-8'))
    group=s.Parser(layout['template']).documents()[0][layout['values_slot']][0]
    if a(row[0])!=a(group) or int(a(row[1]))!=len(row)-2:raise ValueError('Invalid enum value collection')
    generated={str(uuid.UUID(a(body[1][slot]))) for slot in layout['generated_slots']}
    if len(generated)!=len(layout['generated_slots']) or oid in generated:raise ValueError('Duplicate enum generated type UUID')
    names=set();value_ids=set()
    for item in row[2:]:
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


def form_relations(xml,request,parent,previous,raw=None,storage=None,*,target_raw=None):
    """Reconcile proven form type dependencies, retaining opaque relations."""
    import form_attribute_types,native_references,metadata_type_references,metadata_type_sets
    import native_form_reader,compiled_graph,form_register_records,form_reference_paths,common_form_attributes
    result=dict(previous);reader=native_references.catalog(request)
    names={reference_name(ref)[:2] for ref in required(xml) if ref}
    final={reader.select(*name,label='Referenced form type').object_id for name in names}
    refs=form_attribute_types.required(xml,request.get('_compiled_types'))
    final.update(metadata_type_references.required_object_ids(refs,reader,storage))
    constants_type=metadata_type_sets.profile()[metadata_type_sets.CONSTANTS_SET]
    dynamic_type=metadata_type_sets.profile()[metadata_type_sets.DYNAMIC_LIST]
    constant_class=ids.class_id('Constant')
    target_index=request.get('_compiled_types')
    indexed_form=target_raw is not None and bool(getattr(target_index,'inventory',{}))
    document_form=indexed_form and target_index.inventory.get(parent,{}).get('kind')=='Document'
    target_form=None
    if indexed_form or common_form_attributes.records(target_index) or refs & {metadata_type_sets.CONSTANTS_SET,metadata_type_sets.DYNAMIC_LIST}:
        if target_raw is None:raise ValueError('Platform form attribute requires a compiled interface')
        target_form=native_form_reader.bundle(target_raw)
    if target_form is not None:
        final.update(common_form_attributes.bound_links(target_form,target_index))
    if indexed_form:
        final.update(form_reference_paths.Resolver(target_index).bound_links(target_form,parent))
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
    if raw is not None:
        # The source index remains bound to source versions and includes
        # owners removed from the final declaration index.
        # Source type ownership needs UUIDs, not a particular UI/attribute
        # layout. The final compiled interface is validated independently.
        form=native_form_reader.bundle(raw)
        atoms=compiled_graph.atoms(form)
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
            tables.update(form_reference_paths.Resolver(source_index).bound_links(form,parent))
        managed.update(tables)
        if tables-final and target_raw is not None:
            final.update(tables & compiled_graph.atoms(target_form or native_form_reader.bundle(target_raw)))
        for oid in managed:
            if oid!=parent and oid not in final and result.get(oid)==1:result.pop(oid)
    result[parent]=1
    for oid in sorted(final):
        if oid!=parent:result[oid]=1
    return [s.atom(len(result))]+[s.atom(key) for key in result]+[s.atom(flag) for flag in result.values()]


def main():
    from serializer_cli import run
    run(plan)


if __name__=='__main__':main()
