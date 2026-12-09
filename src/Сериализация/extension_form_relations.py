"""Verify whole managed form streams against the source and compiled CFE."""
import compiled_graph
import compiled_metadata
import configuration_export
import extension_image
import external_dependencies
import form_attribute_types
import form_conditional_appearance
import metadata_identifiers
import metadata_references
import metadata_targets
import metadata_type_references
import native_metadata as native
import native_object_reader
import native_form_reader
import native_references
import native_streams


def context(platform, inventory, records, objects, root, *, renames=None):
    index=compiled_graph.TypeIndex(inventory,records,platform,include_extension=True)
    request=dict(platform=platform,_compiled_types=index)
    verified={oid:(row['old_name'],row['name']) for oid,row in (renames or {}).items()}
    reader=native_references.Catalog(request,metadata_targets.final(objects,inventory,verified_renames=verified),
                                    source_objects=objects)
    reader.register(root,records[root],native_references.feature_ids(objects[root][0]))
    request['_native_references']=reader
    return request


def verify_binding(index, descriptor, path, root):
    oid, cls, parent, name=(native.val(descriptor[field]) for field in (1,2,3,9))
    q=configuration_export.Q
    row=index.inventory.get(oid)
    if (row is None or row['kind'] not in ('CommonForm','Form') or parent not in index.inventory
            or (row['kind']=='CommonForm')!=(parent==root) or row['path'][:-4]+'/Ext/Form.xml'!=path
            or row['node'].findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own')):
        raise ValueError('Extension form type edit requires a verified own form: '+oid)
    facts=index.facts(oid)
    if (facts.class_id,facts.parent_id,facts.name)!=(cls,parent,name):
        raise ValueError('Extension form class or parent differs from the archive descriptor: '+oid)
    kind=configuration_export.runtime_kind(row,index.inventory)
    return parent,kind if kind=='CommonForm' else kind.removesuffix('Form')


def named_value_bindings(xml, layout, request):
    refs={ref for ref in metadata_references.required(xml)
          if metadata_references.reference_name(ref)[2] in ('enum','predefined')}
    if not refs:
        return {}
    index=request['_compiled_types']
    reader=request['_native_references']
    enum_names={name for _,name,category,_ in map(metadata_references.reference_name,refs) if category=='enum'}
    for name in enum_names:
        identity=reader.select('Enum',name,label='Extension form enum')
        oid=identity.object_id
        reader.register(oid,index.image[oid],index.facts(oid).features)
    bindings=metadata_references.resolve_named_values(refs,request,None)
    if not set(bindings.values())<=set(metadata_references.form_value_pairs(layout)):
        raise ValueError('Extension form is missing verified native named values')
    return bindings


def conditional_style_bindings(xml, layout, index):
    names = {name for internal,name in form_conditional_appearance.xml_style_references(xml.encode('utf-8'))
             if not internal}
    actual = form_conditional_appearance.native_style_ids(native_form_reader.bundle(layout))
    if not names and not actual:
        return set()
    declared = set()
    for name in names:
        matches = [oid for oid,row in index.inventory.items() if row['kind']=='StyleItem'
                   and row['name']==name and row['node'].findtext(configuration_export.Q+'Properties/'+configuration_export.Q+'Type')=='Color']
        if len(matches)!=1:
            raise ValueError('Unverified extension conditional StyleItem color: '+name)
        owner, = matches
        index.facts(owner)
        declared.add(owner)
    if declared!=actual:
        raise ValueError('Extension conditional StyleItem colors differ from the native bindings')
    return actual


def verify_update(oid, xml, layouts, references, previous, parent, kind, requests, inventory, *, rebound=False, types=None):
    allowed=[]
    values=[]
    for source,layout,request in zip(xml,layouts,requests):
        index=request['_compiled_types']
        cls=index.facts(oid).class_id
        owner=native.Parser(index.image[parent].decode('utf-8-sig')).documents()
        groups=native_object_reader.stored_collections(owner,index.inventory[parent]['kind'],(cls,))
        if oid not in groups.get(cls,()):
            raise ValueError('Extension form is missing from its native owner collection: '+oid)
        bindings=named_value_bindings(source,layout,request)
        values.append(bindings)
        compiled_metadata.validate_form_interface(source,owner[0],kind,layout,request,parent=parent)
        value_ids={value for pair in bindings.values() for value in pair}
        styles=conditional_style_bindings(source,layout,index)
        allowed.append(value_ids|styles|set(form_attribute_types.resolve(source,request).values()))
    if rebound:
        old,new=values
        redirects={old[name]:new[name][1] for name in old.keys() & new.keys()
                   if old[name][0]==new[name][0] and old[name][1]!=new[name][1]}
        metadata_references.verify_native_substitutions(*layouts,redirects,form=True,types=types)
    old_types,new_types=allowed
    old_refs,new_refs=references
    if (old_refs-new_refs)-(old_types-new_types) or (new_refs-old_refs)-(new_types-old_types):
        raise ValueError('Extension form references changed outside verified types, named values and conditional style colors: '+oid)
    old_layout,new_layout=layouts
    old_xml,new_xml=xml
    old_request,new_request=requests
    observed=metadata_references.form_relations(old_xml,old_request,parent,{},target_raw=old_layout)
    if not native.metadata_relations(observed).items()<=previous.items():
        raise ValueError('Extension form source relations differ from its verified layout: '+oid)
    final=metadata_references.form_relations(new_xml,new_request,parent,previous,raw=old_layout,target_raw=new_layout)
    if not native.metadata_relations(final).keys()<=inventory.keys():
        raise ValueError('Extension form relations refer outside the final repository: '+oid)
    return final


def verify_type_substitution(key, before, after, types):
    try:
        metadata_references.verify_native_substitutions(before,after,{},form=True,types=types)
    except ValueError as error:
        raise ValueError('Extension form differs beyond its verified TypeId substitutions: '+key) from error


def prepare(binding, source, candidate, image, before, after, changed, outputs, platform, *, objects=None,rebound=(),
            replacements=None):
    candidates={}
    for key in changed:
        row=binding.records[key]
        oid=row['object_id']
        kind=metadata_identifiers.class_labels().get(row['class_id'])
        if not kind or not kind.endswith('Form') or key!=oid+'.0':
            continue
        if native_streams.routes(kind).get('.0',{}).get('codec')!='ManagedForm':
            continue
        layout,=(path for path in outputs[key] if path.endswith('/Ext/Form.xml'))
        unchanged=configuration_export.file_equal(layout,before,after)
        if key in rebound and not unchanged:
            raise ValueError('Rebound form must retain the whole source XML: '+layout)
        if key in rebound or not unchanged or replacements:
            candidates[oid]=key,layout,unchanged
    if set(rebound)-{key for key,_,_ in candidates.values()}:
        raise ValueError('Rebound form has no verified stream')
    if not candidates:
        return {},{},objects
    requests=None
    relations={}
    retargeted={}
    with extension_image.open_records(source,binding.image) as original, extension_image.open_records(candidate,image) as compiled:
        for oid,(key,path,unchanged) in candidates.items():
            layouts=original[key],compiled[key]
            old_refs,new_refs=map(external_dependencies.form_ids,layouts)
            if old_refs==new_refs and key not in rebound and not (unchanged and replacements):
                continue
            if requests is None:
                inventories=[configuration_export.inventory(files.base,file_backed=True,files=files)[2]
                             for files in (before,after)]
                objects=objects if objects is not None else binding.documents()
                requests=[context(platform,inventories[0],original,objects,binding.root_id),
                          context(platform,inventories[1],compiled,objects,binding.root_id)]
                requests[1]['_source_types']=requests[0]['_compiled_types']
            xml=tuple(configuration_export.form_xml(inventory[oid],files)
                      for inventory,files in zip(inventories,(before,after)))
            types={}
            if unchanged and replacements:
                source_index,target_index=(request['_compiled_types'] for request in requests)
                names=form_attribute_types.required(xml[0],source_index)
                types=metadata_type_references.replacement_types(names,source_index,target_index,replacements)
                if types and all(configuration_export.file_equal(file,before,after) for file in outputs[key]):
                    if key not in rebound:
                        verify_type_substitution(key,*layouts,types)
                    retargeted[key]=types
            if unchanged and key not in rebound and not types:
                continue
            descriptor=objects[oid][0]
            owner=verify_binding(requests[0]['_compiled_types'],descriptor,path,binding.root_id)
            new_owner=verify_binding(requests[1]['_compiled_types'],descriptor,path,binding.root_id)
            if owner!=new_owner:
                raise ValueError('Extension form type edit changes its owner class: '+oid)
            parent,kind=owner
            previous=native.metadata_relations(descriptor[14])
            relations[oid]=verify_update(oid,xml,layouts,(old_refs,new_refs),previous,
                                         parent,kind,requests,inventories[1],rebound=key in rebound,types=types)
    return relations,retargeted,objects
