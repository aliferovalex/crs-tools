"""Verify whole managed form streams against the source and compiled CFE."""
from crs_tools.metadata import compiled_graph
from crs_tools.changes import command_name_projection
from crs_tools.changes import compiled_metadata
from crs_tools.exports import configuration_inventory
from crs_tools.compiler import export_xml
from crs_tools.changes import extension_image
from crs_tools.changes import extension_property_states
from crs_tools.changes import role_name_projection
from crs_tools.changes import external_dependencies
from crs_tools.changes import form_attribute_types
from crs_tools.changes import form_conditional_appearance
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.changes import metadata_targets
from crs_tools.changes import metadata_type_references
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.metadata.forms import native_form_reader
from crs_tools.changes import native_references
from crs_tools.metadata import native_streams
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


def context(platform, inventory, records, objects, root, *, renames=None):
    index=compiled_graph.TypeIndex(inventory,records,platform,include_extension=True)
    request=dict(platform=platform,_compiled_types=index)
    verified={oid:(row['old_name'],row['name']) for oid,row in (renames or {}).items()}
    reader=native_references.Catalog(request,metadata_targets.final(objects,inventory,verified_renames=verified),
                                    source_objects=objects)
    reader.register(root,records[root],native_references.feature_ids(objects[root][0]))
    request['_native_references']=reader
    return request


def verify_binding(index, descriptor, path, root, *, adopted=False):
    oid, cls, parent, name=(native.val(descriptor[field]) for field in (1,2,3,9))
    row=index.inventory.get(oid)
    if (row is None or row['kind'] not in ('CommonForm','Form') or parent not in index.inventory
            or (row['kind']=='CommonForm')!=(parent==root) or row['path'][:-4]+'/Ext/Form.xml'!=path):
        raise ValueError('Extension form type edit requires a verified stored form: '+oid)
    q=export_xml.Q
    expected=('Adopted',) if adopted else (None,'Own')
    if row['node'].findtext(q+'Properties/'+q+'ObjectBelonging') not in expected:
        raise ValueError('Extension form adoption differs from its verified layout: '+oid)
    facts=index.facts(oid)
    if (facts.class_id,facts.parent_id,facts.name)!=(cls,parent,name):
        raise ValueError('Extension form class or parent differs from the archive descriptor: '+oid)
    owner=native.Parser(index.image[parent].decode('utf-8-sig')).documents()
    groups=native_object_reader.stored_collections(owner,index.inventory[parent]['kind'],(cls,))
    if oid not in groups.get(cls,()):
        raise ValueError('Extension form is missing from its native owner collection: '+oid)
    kind=configuration_inventory.runtime_kind(row,index.inventory)
    return parent,kind if kind=='CommonForm' else kind.removesuffix('Form')


def adopted_form(record,body,layout,xml):
    """Verify the adopted form binding and extract the local interface for reference checks."""
    q=export_xml.Q
    states=extension_property_states
    props=record['node'].find(q+'Properties')
    belonging=props.findtext(q+'ObjectBelonging')
    if belonging in (None,'Own') and layout is None:
        return None
    oid=record['id']
    if belonging!='Adopted' or layout is None:
        raise ValueError('Extension form adoption differs from its native layout: '+oid)
    flags=states.native_state(body,oid,record['name'])
    declared=[entry.findtext(states.XR+'State') for entry in record['node'].findall(q+'InternalInfo/'+states.XR+'PropertyState')
              if entry.findtext(states.XR+'Property')=='Form']
    if (flags is None or declared!=['Extended'] or flags[3].get(states.STATE_IDS['Form'])!='3'
            or flags[3].get(states.STATE_IDS['FormType'])!='2' or props.findtext(q+'FormType')!='Managed'
            or props.findtext(q+'ExtendedConfigurationObject')!=flags[2]):
        raise ValueError('Extension form adoption differs from its native declaration: '+oid)
    document,scopes=xml_namespaces.parse(xml)
    base_tag=compiled_metadata.FORM+'BaseForm'
    bases=document.findall(base_tag)
    if len(bases)!=1 or len(list(document.iter(base_tag)))!=1 or bases[0].get('version')!=document.get('version'):
        raise ValueError('Adopted managed form requires one verified BaseForm: '+oid)
    base,=bases
    raw=xml.encode('utf-8')
    start,end=xml_compare.element_spans(raw,document,{base})[base]
    local_xml=(raw[:start]+raw[end:]).decode('utf-8')
    local_layout,inherited=layout
    return local_xml,local_layout,(flags[2],xml_compare.canonical(base,scopes),inherited)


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
                   and row['name']==name and row['node'].findtext(export_xml.Q+'Properties/'+export_xml.Q+'Type')=='Color']
        if len(matches)!=1:
            raise ValueError('Unverified extension conditional StyleItem color: '+name)
        owner, = matches
        index.facts(owner)
        declared.add(owner)
    if declared!=actual:
        raise ValueError('Extension conditional StyleItem colors differ from the native bindings')
    return actual


def verify_source_relations(oid,xml,request,parent,layout,previous):
    observed=metadata_references.form_relations(xml,request,parent,{},target_raw=layout)
    if not native.metadata_relations(observed).items()<=previous.items():
        raise ValueError('Extension form source relations differ from its verified layout: '+oid)


def verify_update(oid, xml, layouts, references, previous, parent, kind, requests, inventory, *,
                  rebound=False, types=None, module=None, commands=None,edited_path=None):
    allowed=[]
    values=[]
    for source,layout,request in zip(xml,layouts,requests):
        index=request['_compiled_types']
        owner=native.Parser(index.image[parent].decode('utf-8-sig')).documents()
        bindings=named_value_bindings(source,layout,request)
        values.append(bindings)
        compiled_metadata.validate_form_interface(source,owner[0],kind,layout,request,parent=parent)
        value_ids={value for pair in bindings.values() for value in pair}
        styles=conditional_style_bindings(source,layout,index)
        allowed.append(value_ids|styles|set(form_attribute_types.resolve(source,request).values()))
    pairs,edits=commands or ({},())
    if rebound:
        old,new=values
        redirects={old[name]:new[name][1] for name in old.keys() & new.keys()
                   if old[name][0]==new[name][0] and old[name][1]!=new[name][1]}
        metadata_references.verify_native_substitutions(*layouts,redirects,form=True,types=types,module=module,
                                                       command_edits=edits)
    allowed[0].update(pairs)
    allowed[1].update(pairs.values())
    old_owners,new_owners=set(),set()
    if edited_path:
        selectors=[command_name_projection.selector_dependencies(request,edited_path,source,layout)
                   for request,source,layout in zip(requests,xml,layouts)]
        for verified,bindings in zip(allowed,selectors):
            verified.update(bindings)
        old_owners,new_owners=(set(bindings.values())-{oid} for bindings in selectors)
    old_types,new_types=allowed
    old_refs,new_refs=references
    if (old_refs-new_refs)-(old_types-new_types) or (new_refs-old_refs)-(new_types-old_types):
        raise ValueError('Extension form references changed outside verified types, commands, named values and conditional style colors: '+oid)
    old_layout,new_layout=layouts
    old_xml,new_xml=xml
    old_request,new_request=requests
    verify_source_relations(oid,old_xml,old_request,parent,old_layout,previous)
    retained=dict(previous)
    for old,new in pairs.items():
        if old not in old_request['_compiled_types'].inventory:
            # Inline commands retain the dependency on their stored owner.
            continue
        if old in new_refs or old in inventory or new not in inventory:
            raise ValueError('Extension form selector differs from its stored dependency: '+old)
        old_owners.add(old)
        new_owners.add(new)
    if missing:=old_owners-previous.keys():
        raise ValueError('Extension form selector differs from its stored dependency: '+min(missing))
    final=metadata_references.form_relations(new_xml,new_request,parent,retained,raw=old_layout,target_raw=new_layout,
                                             weak_owners=new_owners,old_weak_owners=old_owners-new_refs)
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
        unchanged=configuration_inventory.file_equal(layout,before,after)
        if key in rebound and not unchanged:
            raise ValueError('Rebound form must retain the whole source XML: '+layout)
        candidates[oid]=key,layout,unchanged
    if set(rebound)-{key for key,_,_ in candidates.values()}:
        raise ValueError('Rebound form has no verified stream')
    if not candidates:
        return {},{},{},objects
    requests=None
    relations={}
    retargeted={}
    command_names=None
    command_targets={}
    with extension_image.open_records(source,binding.image) as original, extension_image.open_records(candidate,image) as compiled:
        for oid,(key,path,unchanged) in candidates.items():
            layouts=original[key],compiled[key]
            adopted=tuple(native_form_reader.adopted_layout(layout) for layout in layouts)
            adopted_edit=any(view is not None for view in adopted)
            module=None
            if unchanged and not adopted_edit:
                companion=path[:-4]+'/Module.bsl'
                if companion in after and not configuration_inventory.file_equal(companion,before,after):
                    module=companion,after[companion]
            if not adopted_edit and unchanged and key not in rebound and not replacements and not module:
                continue
            if adopted_edit:
                layouts=tuple(view[0] if view is not None else layout for view,layout in zip(adopted,layouts))
            old_refs,new_refs=map(external_dependencies.form_ids,layouts)
            combined=bool(module and old_refs!=new_refs)
            if not adopted_edit and old_refs==new_refs and key not in rebound and not (unchanged and replacements):
                continue
            if requests is None:
                inventories=[configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
                             for files in (before,after)]
                objects=objects if objects is not None else binding.documents()
                requests=[context(platform,inventories[0],original,objects,binding.root_id),
                          context(platform,inventories[1],compiled,objects,binding.root_id)]
                requests[1]['_source_types']=requests[0]['_compiled_types']
            xml=tuple(export_xml.form_xml(inventory[oid],files)
                      for inventory,files in zip(inventories,(before,after)))
            if adopted_edit:
                old,new=(adopted_form(inventory[oid],records[oid],view,definition)
                         for inventory,records,view,definition in zip(inventories,(original,compiled),adopted,xml))
                if old is None or new is None or old[2]!=new[2]:
                    raise ValueError('Extension form edit changed its inherited layout or adoption binding: '+oid)
                xml=(old[0],new[0])
            commands=None
            if not adopted_edit and (key in rebound or old_refs!=new_refs):
                if command_names is None:
                    source_index,target_index=(request['_compiled_types'] for request in requests)
                    command_names=role_name_projection.named_replacements(
                        source_index,target_index,replacements or {},changed)
                commands=command_name_projection.form_command_substitutions(path,before[path],layouts[0],command_names,
                    target=None if unchanged else (after[path],layouts[1]))
                if commands[0]:
                    command_targets[key]=commands[0]
            verify_slots=key in rebound or combined or (unchanged and key in command_targets)
            types={}
            if unchanged and replacements:
                source_index,target_index=(request['_compiled_types'] for request in requests)
                names=form_attribute_types.required(xml[0],source_index)
                types=metadata_type_references.replacement_types(names,source_index,target_index,replacements)
                if types and all(configuration_inventory.file_equal(file,before,after) for file in outputs[key]):
                    if not verify_slots:
                        verify_type_substitution(key,*layouts,types)
                    retargeted[key]=types
            needs_relations=(verify_slots or types or (not unchanged and old_refs!=new_refs))
            if not adopted_edit and not needs_relations:
                continue
            descriptor=objects[oid][0]
            owner,new_owner=(verify_binding(request['_compiled_types'],descriptor,path,binding.root_id,adopted=adopted_edit)
                             for request in requests)
            if owner!=new_owner:
                raise ValueError('Extension form type edit changes its owner class: '+oid)
            if not needs_relations:
                continue
            parent,kind=owner
            previous=native.metadata_relations(descriptor[14])
            relations[oid]=verify_update(oid,xml,layouts,(old_refs,new_refs),previous,
                                         parent,kind,requests,inventories[1],rebound=verify_slots,
                                         types=types,module=module,commands=commands,
                                         edited_path=path if not unchanged and not adopted_edit else None)
    return relations,retargeted,command_targets,objects
