"""Verify whole extension declaration references and reconcile their relations."""
from dataclasses import dataclass

from crs_tools.changes import compiled_dependencies
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.compiler import common_attribute_references
from crs_tools.exports import configuration_inventory
from crs_tools.compiler import export_xml
from crs_tools.changes import extension_adopted_type
from crs_tools.changes import extension_assignments
from crs_tools.changes import extension_image
from crs_tools.changes import predefined_rebinding
from crs_tools.metadata import native_asset_owners, native_predefined_reader
from crs_tools.changes import extension_properties
from crs_tools.changes import extension_property_states
from crs_tools.changes import extension_task_addressing
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.changes import metadata_type_references
from crs_tools.metadata import native_commands
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_picture
from crs_tools.metadata.native_resource_references import STANDARD_COMMAND_GROUP_IDS, STANDARD_COMMAND_GROUPS
from crs_tools.metadata import native_streams
from crs_tools.runtime import platform_profiles
from crs_tools.changes.partial_subsystem_content import CONTENT, items
from crs_tools.formats import xml_namespaces
from crs_tools.changes import xml_metadata_references
from crs_tools.formats.xml_qnames import XSI, qname


OPTION_KINDS=set(native_object_reader.FUNCTIONAL_OPTION_FIELDS)
TYPE_KINDS={kind for kind in native_object_reader.TYPE_PATTERN_LAYOUTS
            if native_object_reader.declaration_type_property(kind)=='Type'}
REFERENCE_KINDS=set(native_object_reader.DECLARATION_REFERENCE_SLOTS)
HANDLER_FIELDS={'EventSubscription':'Handler','ScheduledJob':'MethodName'}
DIRECT_REFERENCE_KINDS={'PaletteColor'}|native_picture.DECLARATION_SLOTS.keys()|OPTION_KINDS|REFERENCE_KINDS
BODY_RELATION_KINDS=DIRECT_REFERENCE_KINDS|TYPE_KINDS|HANDLER_FIELDS.keys()
REFERENCE_VALUES={'Group','Location'}|common_attribute_references.SEPARATION_SLOTS.keys()
REFERENCE_LISTS={'Content','Use','RegisteredDocuments','Documents','RegisterRecords'}
QUALIFIED_REFERENCES={'Color','Picture',*HANDLER_FIELDS.values()}


@dataclass(frozen=True)
class BodyRelationEdit:
    relations: list
    assignments: dict
    masked_fields: frozenset
    rebound: bool = False
    retargeted_fields: tuple = ()


def declares_picture_reference(node):
    return native_picture.reference_label(node).startswith(native_picture.REFERENCE_PREFIXES)


def verify_subsystem_content(index,oid,documents,root,scopes,node,*,allow_inherited):
    own=node.findtext(export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging') in (None,'Own')
    if not (own or allow_inherited):
        raise ValueError('Subsystem Content requires an own extension declaration: '+oid)
    contents=node.findall(CONTENT)
    declared=list(items(root,scopes))
    if len(contents)!=1:
        raise ValueError('Missing or duplicate extension Subsystem Content: '+oid)
    content,=contents
    if (content.attrib or (content.text or '').strip() or len(content)!=len(declared)
            or any(len(node) or set(node.attrib)!={XSI+'type'} or (node.tail or '').strip() for _,node,_ in declared)):
        raise ValueError('Unsupported extension Subsystem Content declaration: '+oid)
    values=tuple(value for value,_ in native_object_reader.subsystem_content_atoms(documents))
    if [name for _,_,name in declared]!=[index.metadata_path(value) for value in values]:
        raise ValueError('Extension Subsystem Content differs from its ordered native references: '+oid)
    return values


def verify_command_group(index,oid,documents,node,*,allow_inherited):
    q=export_xml.Q
    fields=node.findall(q+'Properties/'+q+'Group')
    belonging=node.findtext(q+'Properties/'+q+'ObjectBelonging')
    if belonging=='Adopted' and allow_inherited:
        if fields or native.val(native_commands.common_group_atom(documents,allow_empty=True))!=native.ZERO:
            raise ValueError('Adopted CommonCommand must retain its inherited Group: '+oid)
        return native.ZERO
    if belonging not in (None,'Own'):
        raise ValueError('Command Group requires an own extension declaration: '+oid)
    if len(fields)!=1 or fields[0].attrib or len(fields[0]) or not (fields[0].text or '').strip():
        raise ValueError('Invalid extension CommonCommand Group declaration: '+oid)
    label=fields[0].text.strip()
    value=native.val(native_commands.common_group_atom(documents))
    if value in STANDARD_COMMAND_GROUPS:
        expected=STANDARD_COMMAND_GROUP_IDS.get(label,label.removeprefix('0:') if label.startswith('0:') else None)
    elif index.inventory.get(value,{}).get('kind')=='CommandGroup':
        path=index.metadata_path(value)
        expected=value if label in (path,'0:'+value) else None
    else:
        raise ValueError('Extension command group is absent from the verified declarations: '+value)
    if expected!=value:
        raise ValueError('Extension command Group differs from its native UUID: '+oid)
    return value


def reference_path(index,value):
    if value in index.inventory:
        return index.metadata_path(value)
    owner=index.owner_for_feature(value)
    if owner is None:
        raise ValueError('Extension declaration references an unverified UUID: '+value)
    paths=[chain for chain,feature in compiled_graph.named_features(index.inventory[owner]).items() if feature==value]
    if len(paths)!=1:
        raise ValueError('Extension declaration references an unnamed native feature: '+value)
    chain,=paths
    body=native.Parser(index.image[owner].decode('utf-8-sig')).documents()
    native_identity.common_identity(body,value,chain[-1][1])
    return '.'.join([index.metadata_path(owner),*(tag.removeprefix(export_xml.Q)+'.'+name for tag,name in chain)])


def verify_functional_option(index,record,body,xml):
    oid,kind=record['id'],record['kind']
    _,scopes,node=extension_properties.declaration(xml,oid,kind,record['name'])
    q=export_xml.Q
    xr='{'+xml_namespaces.READABLE+'}'
    if node.findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own'):
        raise ValueError('Functional option requires an own extension declaration: '+oid)
    docs=native.Parser(body.decode('utf-8-sig')).documents()
    fields=native_object_reader.functional_option_fields(docs,oid,kind)
    values={}
    for field,position in native_object_reader.FUNCTIONAL_OPTION_FIELDS[kind].items():
        declared=node.findall(q+'Properties/'+q+field)
        if len(declared)!=1 or declared[0].attrib:
            raise ValueError(f'Invalid extension {kind} {field} declaration: {oid}')
        target,=declared
        atom=fields[position]
        if field=='Location':
            if len(target) or not native_object_reader.plain_token(atom):
                raise ValueError('Invalid extension functional option Location: '+oid)
            value=native.val(atom)
            if value!=native.ZERO:
                value=native_identity.identifier(value)
            expected='' if value==native.ZERO else reference_path(index,value)
            observed=(target.text or '').strip()
        elif field=='PrivilegedGetMode':
            if len(target) or not native_object_reader.plain_token(atom) or native.val(atom) not in ('0','1'):
                raise ValueError('Invalid extension functional option PrivilegedGetMode: '+oid)
            value=native.val(atom)=='1'
            expected=str(value).lower()
            observed=(target.text or '').strip()
        else:
            wrapped=field=='Content'
            value=native_object_reader.metadata_reference_list_values(atom,wrapped=wrapped)
            expected=[reference_path(index,key) for key in value]
            observed=[]
            if (target.text or '').strip():
                raise ValueError('Invalid extension functional option reference list: '+oid)
            for item in target:
                marker=item.get(XSI+'type')
                valid=(item.tag==xr+'Object' and not item.attrib) if wrapped else (
                    item.tag==xr+'Item' and set(item.attrib)=={XSI+'type'} and marker
                    and qname(marker,scopes[item])==(xml_namespaces.READABLE,'MDObjectRef'))
                if not valid or len(item) or (item.tail or '').strip():
                    raise ValueError(f'Invalid extension {kind} {field} reference: {oid}')
                observed.append((item.text or '').strip())
        if observed!=expected:
            raise ValueError(f'Extension {kind} {field} differs from its native value: {oid}')
        values[field]=value
    return values


def verify_type_pattern(index,declared,pattern,scopes,kind,oid,*,field='Type'):
    if not pattern or native.render(pattern[0])!='"Pattern"':
        raise ValueError(f'Unsupported native {kind} {field} pattern: {oid}')
    names=metadata_type_references.required_nodes(declared.iter(),index,scopes)
    if metadata_type_references.type_ids(pattern)!=set(index.resolve_required(names).values()):
        raise ValueError(f'Extension {kind} {field} UUIDs differ from the verified declaration: {oid}')
    return native.render(pattern),index.object_ids_required(names)


def verify_common_attribute_fields(index,node,documents,oid):
    q=export_xml.Q
    xr=compiled_graph.XR
    props=q+'Properties/'
    body=common_attribute_references.descriptor(documents)
    composition=common_attribute_references.composition(body)
    separation=common_attribute_references.separation_values(body)
    content=node.findall(props+q+'Content')
    member_tags=[xr+field for field in ('Metadata','Use','ConditionalSeparation')]

    def name(value):
        return '' if value==native.ZERO else index.metadata_path(value)

    codes={code:label for label,code in common_attribute_references.USE.items()}
    expected=[(name(owner),codes[use],name(condition)) for owner,(use,condition) in composition.items()]
    if (len(content)!=1 or content[0].attrib or (content[0].text or '').strip()
            or any(item.tag!=xr+'Item' or item.attrib or (item.text or '').strip()
                   or [field.tag for field in item]!=member_tags or any(field.attrib or len(field) for field in item)
                   for item in content[0])
            or [tuple((field.text or '').strip() for field in item) for item in content[0]]!=expected):
        raise ValueError('Extension common attribute content differs from its ordered native members: '+oid)
    for field,value in separation.items():
        declared=node.findall(props+q+field)
        if (len(declared)!=1 or declared[0].attrib or len(declared[0])
                or (declared[0].text or '').strip()!=name(value)):
            raise ValueError(f'Extension common attribute {field} differs from its native UUID: {oid}')
    return dict(separation,Content=tuple((owner,use,condition) for owner,(use,condition) in composition.items()))


def verify_declaration_references(index,record,body,xml,*,allow_inherited=False):
    oid,kind=record['id'],record['kind']
    _,scopes,node=extension_properties.declaration(xml,oid,kind,record['name'])
    q=export_xml.Q
    belonging=node.findtext(q+'Properties/'+q+'ObjectBelonging')
    inherited=allow_inherited and belonging=='Adopted'
    if not inherited and belonging not in (None,'Own'):
        raise ValueError('Reference changes require an own extension declaration: '+oid)
    docs=native.Parser(body.decode('utf-8-sig')).documents()
    fields=native_object_reader.declaration_reference_fields(docs,oid,kind,index.platform)
    if inherited:
        xr=compiled_graph.XR
        overrides={state.findtext(xr+'Property') for state in node.findall(q+'InternalInfo/'+xr+'PropertyState')
                   if state.findtext(xr+'State')=='Extended'}
        for field,container in fields.items():
            empty=(native.render(container)=='{"Pattern"}' if field=='Type'
                   else not native_object_reader.metadata_reference_list_values(container))
            if not empty or field in overrides or node.find(q+'Properties/'+q+field) is not None:
                raise ValueError(f'Unsupported inherited extension {kind} {field} declaration: {oid}')
        values={}
    else:
        values=verify_reference_properties(index,node,scopes,fields,kind,oid)
    if kind in native_object_reader.DOCUMENT_COLLECTION_CHILDREN:
        child=native_object_reader.DOCUMENT_COLLECTION_CHILDREN[kind]
        _,_,native_rows=native_object_reader.document_collection_rows(docs,oid,kind)
        xml_rows=node.findall(q+'ChildObjects/'+q+child)
        if inherited and (xml_rows or native_rows):
            raise ValueError(f'Unsupported inherited extension {kind} {child} declaration: {oid}')
        declared=[(native_identity.identifier(row.get('uuid','')),row.findtext(q+'Properties/'+q+'Name')) for row in xml_rows]
        if declared!=[(identity,name) for identity,(name,_) in native_rows.items()]:
            raise ValueError(f'Extension {kind} {child} names, identities or order differ from their native rows: {oid}')
        references=set()
        for row,(identity,_) in zip(xml_rows,declared):
            _,containers=native_rows[identity]
            fields=verify_reference_properties(index,row,scopes,containers,child,identity)
            for name,value in fields.items():
                references.update(value[1] if name=='Type' else value)
        values['InlineReferences']=frozenset(references)
    return values


def verify_reference_properties(index,node,scopes,containers,kind,oid):
    values={}
    for field,container in containers.items():
        nodes=node.findall(export_xml.Q+'Properties/'+export_xml.Q+field)
        if len(nodes)!=1 or nodes[0].attrib:
            raise ValueError(f'Invalid extension {kind} {field} declaration: {oid}')
        declared,=nodes
        if field=='Type':
            values[field]=verify_type_pattern(index,declared,container,scopes,kind,oid)
            continue
        value=native_object_reader.metadata_reference_list_values(container)
        expected=[reference_path(index,key) for key in value]
        observed=[]
        if (declared.text or '').strip():
            raise ValueError(f'Invalid extension {kind} {field} reference list: {oid}')
        for item in declared:
            xsi_type=item.get(XSI+'type')
            if (item.tag!=compiled_graph.XR+'Item' or len(item) or (item.tail or '').strip()
                    or set(item.attrib)!={XSI+'type'} or not xsi_type
                    or qname(xsi_type,scopes[item])!=(xml_namespaces.READABLE,'MDObjectRef')):
                raise ValueError(f'Invalid extension {kind} {field} reference: {oid}')
            observed.append((item.text or '').strip())
        if observed!=expected:
            raise ValueError(f'Extension {kind} {field} differs from its ordered native references: {oid}')
        values[field]=value
    return values


def verify_palette_color(index,record,body,xml):
    oid=record['id']
    _,_,node=extension_properties.declaration(xml,oid,'PaletteColor',record['name'])
    q=export_xml.Q
    fields=node.findall(q+'Properties/'+q+'Color')
    docs=native.Parser(body.decode('utf-8-sig')).documents()
    if (len(fields)!=1 or len(fields[0]) or fields[0].attrib
            or node.findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own')
            or native_object_reader.palette_color_field(docs) is None):
        raise ValueError('Unsupported extension PaletteColor declaration: '+oid)
    references,_=xml_metadata_references.read(xml.decode('utf-8-sig'))
    names=xml_metadata_references.replacement_names(references,style_items=True)
    expected={key for key,row in index.inventory.items()
              if row['kind']=='StyleItem' and 'StyleItem.'+row['name'] in names}
    actual=native_object_reader.palette_style_reference(docs)
    if expected!=({actual} if actual else set()):
        raise ValueError('Extension PaletteColor differs from its declared StyleItem: '+oid)
    if actual:
        index.facts(actual)
    return actual or native.ZERO,(fields[0].text or '').strip()


def verify_declared_type(index,oid,kind,node,scopes,documents):
    q=export_xml.Q
    field=native_object_reader.declaration_type_property(kind)
    declared=node.findall(q+'Properties/'+q+field)
    if len(declared)!=1 or declared[0].attrib:
        raise ValueError(f'Invalid extension {kind} {field} declaration: {oid}')
    pattern=native_object_reader.declaration_type_pattern(documents,oid,kind)
    return verify_type_pattern(index,declared[0],pattern,scopes,kind,oid,field=field)


def verify_picture_owner_fields(index,record,body,xml,*,allow_inherited,compare_picture):
    oid,kind=record['id'],record['kind']
    root,scopes,node=extension_properties.declaration(xml,oid,kind,record['name'])
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    fields={}
    own=node.findtext(export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging') in (None,'Own')
    if kind=='Subsystem':
        fields['Content']=verify_subsystem_content(index,oid,documents,root,scopes,node,allow_inherited=allow_inherited)
    if kind=='CommonCommand':
        fields['Group']=verify_command_group(index,oid,documents,node,allow_inherited=allow_inherited)
        if own:
            field=native_object_reader.declaration_type_property(kind)
            fields[field]=verify_declared_type(index,oid,kind,node,scopes,documents)
    if compare_picture or declares_picture_reference(node):
        pictures=node.findall(native_picture.PICTURE_PROPERTY)
        if not own or len(pictures)!=1:
            raise ValueError(f'{kind} Picture requires an own extension declaration: {oid}')
        try:
            field=native_picture.declaration_field(documents,kind)
            fields['Picture']=native_picture.verify_reference(pictures[0],field,index.metadata_path,
                lambda value:compiled_dependencies.identity_owner(index,value))
        except (KeyError,ValueError) as error:
            raise ValueError(f'Cannot verify extension {kind} Picture: {oid}: {error}') from error
    return fields


def verify_fields(index,record,body,xml,*,allow_inherited=False,compare_picture=False):
    kind=record['kind']
    if kind in native_picture.DECLARATION_SLOTS:
        return verify_picture_owner_fields(index,record,body,xml,allow_inherited=allow_inherited,
                                           compare_picture=compare_picture)
    if kind=='PaletteColor':
        return {'Color':verify_palette_color(index,record,body,xml)}
    if kind in HANDLER_FIELDS:
        oid=record['id']
        field=HANDLER_FIELDS[kind]
        _,_,node=extension_properties.declaration(xml,oid,kind,record['name'])
        q=export_xml.Q
        declared=node.findall(q+'Properties/'+q+field)
        handler=native_object_reader.method_handler(native.Parser(body.decode('utf-8-sig')).documents(),kind)
        if (len(declared)!=1 or declared[0].attrib or len(declared[0]) or handler is None
                or node.findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own')):
            raise ValueError(f'Unsupported extension {kind} {field} declaration: {oid}')
        owner,method=handler
        if (index.inventory.get(owner,{}).get('kind')!='CommonModule'
                or declared[0].text!=index.metadata_path(owner)+'.'+method):
            raise ValueError(f'Extension {kind} {field} differs from its native handler: {oid}')
        return {field:handler}
    if kind in REFERENCE_KINDS:
        return verify_declaration_references(index,record,body,xml,allow_inherited=allow_inherited)
    if kind in TYPE_KINDS or extension_adopted_type.matches(record):
        oid=record['id']
        _,scopes,node=extension_properties.declaration(xml,oid,kind,record['name'])
        q=export_xml.Q
        belonging=node.findtext(q+'Properties/'+q+'ObjectBelonging')
        documents=native.Parser(body.decode('utf-8-sig')).documents()
        if kind in extension_adopted_type.TYPE_OWNERS and belonging=='Adopted':
            base=extension_adopted_type.base_pattern(documents,oid,kind,index.platform)
            common=native_identity.common_identity(documents,oid,record['name'])
            registration=extension_adopted_type.registration(common)
            checked,addition=extension_adopted_type.declaration(node,scopes)
            if (registration.binding!=node.findtext(q+'Properties/'+q+'ExtendedConfigurationObject')
                    or (checked is not None)!=registration.checked or (addition is None)!=(registration.addition is None)):
                raise ValueError(f'Adopted {kind} Type state or binding differs from the native declaration: {oid}')
            if addition is not None and platform_profiles.version_parts(index.platform)[:3]<(8,3,20):
                raise ValueError(f'Expanding an adopted {kind} requires platform 8.3.20 or newer')
            patterns,owners=[],set()
            for declared,pattern in ((checked,base),(addition,registration.addition)):
                if declared is None:
                    patterns.append([])
                else:
                    _,required=verify_type_pattern(index,declared,pattern,scopes,kind,oid)
                    patterns.append(pattern)
                    owners.update(required)
            values={'Type':(native.render(patterns),owners)}
            if kind=='CommonAttribute':
                values['DataSeparation']=extension_adopted_type.verified_separation(
                    node,documents,common,addition is not None)
            return values
        if kind=='Constant' and belonging=='Adopted' and allow_inherited:
            if node.findall(q+'Properties/'+q+'Type'):
                raise ValueError('Adopted Constant must retain its inherited Type: '+oid)
            pattern=native_object_reader.declaration_type_pattern(documents,oid,kind)
            return {'Type':(native.render(pattern),set())}
        if belonging not in (None,'Own'):
            raise ValueError(f'{kind} Type requires an own extension declaration: {oid}')
        values={'Type':verify_declared_type(index,oid,kind,node,scopes,documents)}
        if kind=='CommonAttribute':
            values.update(verify_common_attribute_fields(index,node,documents,oid))
        return values
    return verify_functional_option(index,record,body,xml)


def replacement_dependents(binding, changed):
    classes={metadata_identifiers.class_id(kind)
             for kind in BODY_RELATION_KINDS|extension_assignments.FIELDS.keys()|extension_property_states.REFERENCE_TARGETS.keys()}
    return {oid for oid in changed if '.' not in oid and binding.records[oid]['class_id'] in classes}


def reference_replacements(source,target,replacements):
    pairs=dict(replacements)
    for old,new in replacements.items():
        scope=source.metadata_path(old)
        if target.metadata_path(new)==scope:
            before,after=source.inventory[old],target.inventory[new]
            pairs.update((retired,created) for retired,(created,_) in
                         compiled_graph.named_inline_replacements(before,after,scope).items())
    return pairs


def verify_reference_retargets(oid, kind, fields, old, target, replacements):
    for field in fields:
        if field in REFERENCE_VALUES:
            expected=replacements.get(old[field],old[field])
        elif field=='Content' and kind=='CommonAttribute':
            expected=tuple((replacements.get(owner,owner),use,replacements.get(condition,condition))
                           for owner,use,condition in old[field])
        elif field in REFERENCE_LISTS:
            expected=tuple(replacements.get(value,value) for value in old[field])
        elif field in QUALIFIED_REFERENCES:
            owner,qualifier=old[field]
            expected=replacements.get(owner,owner),qualifier
        else:
            expected=old[field]
        if expected!=target[field]:
            raise ValueError(f'Extension reference substitution for {field} differs from the verified replacements: {oid}')


def verify_type_substitution(record,xml,old_type,new_type,indexes,replacements,*,field='Type'):
    oid=record['id']
    old_index,new_index=indexes
    _,scopes,node=extension_properties.declaration(xml,oid,record['kind'],record['name'])
    declared=node.find(export_xml.Q+'Properties/'+export_xml.Q+field)
    names=metadata_type_references.required_nodes(declared.iter(),old_index,scopes)
    types=metadata_type_references.replacement_types(names,old_index,new_index,replacements)
    expected_owners={replacements.get(owner,owner) for owner in old_type[1]}
    if expected_owners!=new_type[1] or not types and old_type[0]!=new_type[0]:
        raise ValueError(f'Extension {field} differs from its verified replacement slots: {oid}')
    if types:
        try:
            metadata_references.verify_native_substitutions(old_type[0].encode(),new_type[0].encode(),{},types=types)
        except ValueError as error:
            raise ValueError(f'Extension {field} differs from its verified replacement slots: {oid}') from error


def prepare(binding,source,candidate,image,before,after,body_files,platform,*,objects=None,rebound=(),
            reference_bodies=(),replacements=None,ordered_type_paths=()):
    replacements=replacements or {}
    classes={metadata_identifiers.class_id(kind):kind for kind in extension_properties.DATA_OWNERS}
    classes.update((metadata_identifiers.class_id(kind),kind)
                   for kind in BODY_RELATION_KINDS|extension_assignments.FIELDS.keys()|extension_property_states.REFERENCE_TARGETS.keys())
    selected={oid:classes[binding.records[oid]['class_id']] for oid in body_files
              if binding.records[oid]['class_id'] in classes}
    if set(rebound)-{oid for oid,kind in selected.items() if kind in extension_properties.DATA_OWNERS}:
        raise ValueError('Rebound extension value has no verified owner')
    if not selected:
        return {},objects
    inventories=[configuration_inventory.inventory(files.base,file_backed=True,files=files)[2] for files in (before,after)]
    redirects=value_redirects(source,binding.image,before,after,*inventories) if rebound else {}
    edits={}
    with extension_image.open_records(source,binding.image) as original, extension_image.open_records(candidate,image) as compiled:
        old_index,new_index=(compiled_graph.TypeIndex(inventory,records,platform,include_extension=True)
                             for inventory,records in zip(inventories,(original,compiled)))
        request=dict(_source_types=old_index,_compiled_types=new_index)
        reference_pairs=reference_replacements(old_index,new_index,replacements) if reference_bodies else {}
        objects=objects if objects is not None else binding.documents()
        for oid,kind in selected.items():
            old,new=(inventory[oid] for inventory in inventories)
            adopted_type=all(extension_adopted_type.matches(row) for row in (old,new))
            unchanged_reference_body=oid in reference_bodies and configuration_inventory.file_equal(new['path'],before,after)
            ordered_type=new['path'] in ordered_type_paths
            changed_assignment=(kind in extension_assignments.FIELDS and (unchanged_reference_body
                                or extension_assignments.declared(old)!=extension_assignments.declared(new)))
            if kind=='Configuration' and not changed_assignment:
                continue
            identity=tuple(native.val(objects[oid][0][field]) for field in (2,3,9))
            for index in (old_index,new_index):
                facts=index.facts(oid)
                if (facts.class_id,facts.parent_id,facts.name)!=identity:
                    raise ValueError(f'Extension {kind} identity differs from archive descriptor: {oid}')
            old_body,new_body=original[oid],compiled[oid]
            previous=native.metadata_relations(objects[oid][0][14])
            change=dict(object_id=oid,object_xml=export_xml.object_xml(new))
            assignments={}
            dimension_edit=False
            overrides=kind in extension_property_states.REFERENCE_TARGETS and all(
                row['node'].findtext(export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging')=='Adopted'
                for row in (old,new))
            if overrides:
                left,right=(extension_property_states.verify_assignments(row,index.inventory,raw)
                            for row,index,raw in ((old,old_index,old_body),(new,new_index,new_body)))
                if kind=='Task':
                    old_dimensions,new_dimensions=(extension_task_addressing.verify(row,index,raw)
                                                   for row,index,raw in ((old,old_index,old_body),(new,new_index,new_body)))
                    dimension_edit=old_dimensions!=new_dimensions
                assignments={field:(left.get(field),right.get(field)) for field in left.keys()|right.keys()
                             if left.get(field)!=right.get(field)}
                if unchanged_reference_body:
                    for field,(prior,final) in assignments.items():
                        if reference_pairs.get(prior)!=final:
                            raise ValueError(f'Native extension {kind}.{field} differs from its verified replacement: {oid}')
            elif kind=='Task':
                left,right=(extension_property_states.own_task_assignments(row,index.inventory,raw)
                            for row,index,raw in ((old,old_index,old_body),(new,new_index,new_body)))
                assignments={field:(left[field],right[field]) for field in left if left[field]!=right[field]}
            elif changed_assignment:
                field,_=extension_assignments.FIELDS[kind]
                left,right=(extension_assignments.verify(row,index.inventory,raw,platform)
                            for row,index,raw in ((old,old_index,old_body),(new,new_index,new_body)))
                if left!=right:
                    if unchanged_reference_body and reference_pairs.get(left)!=right:
                        raise ValueError(f'Native extension {kind}.{field} differs from its verified replacement: {oid}')
                    assignments[field]=left,right
            if kind=='Configuration':
                if assignments:
                    prior,final=assignments['DefaultLanguage']
                    previous.pop(prior,None)
                    if final!=native.ZERO:
                        previous.setdefault(final,0)
                    values=[native.atom(len(previous)),*(native.atom(oid) for oid in previous),
                            *(native.atom(flag) for flag in previous.values())]
                    edits[oid]=BodyRelationEdit(values,assignments,frozenset())
                continue
            if kind in REFERENCE_KINDS:
                (_,old_scopes,old_node),(_,new_scopes,new_node)=(extension_properties.declaration(raw,oid,kind,identity[2])
                                                               for raw in body_files[oid])
                inline_edit=extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes)
                reference_edit=extension_properties.changed_reference_fields(kind,old_node,new_node,old_scopes,new_scopes)
                if not (inline_edit or reference_edit or unchanged_reference_body):
                    continue
            elif kind in extension_properties.DATA_OWNERS and not adopted_type:
                (_,old_scopes,old_node),(_,new_scopes,new_node)=(extension_properties.declaration(raw,oid,kind,identity[2])
                                                               for raw in body_files[oid])
                own=all(node.findtext(export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging') in (None,'Own')
                        for node in (old_node,new_node))
                whole_substitution=oid in rebound or ordered_type
                if whole_substitution:
                    if not own or not configuration_inventory.file_equal(new['path'],before,after):
                        raise ValueError('Extension substitution must retain its whole own declaration: '+oid)
                    refs=metadata_references.required(change['object_xml'])&redirects.keys()
                    types={}
                    if replacements:
                        names=metadata_type_references.required(change['object_xml'],old_index)
                        types=metadata_type_references.replacement_types(names,old_index,new_index,replacements)
                    metadata_references.verify_native_substitutions(old_body,new_body,
                                                                   dict(redirects[ref] for ref in refs),types=types)
                else:
                    eligible=extension_properties.editable_inline_data(kind,old_node,new_node)
                    changed=extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes,groups=eligible)
                    if not (changed or dimension_edit or assignments and (own or overrides)):
                        continue
                source_refs=compiled_dependencies.references(old_index,old,old_body,original,export_xml.object_xml(old))
                if not source_refs.keys()<=previous.keys():
                    raise ValueError(f'Extension {kind} relations differ from their verified source: {oid}')
                relations=compiled_dependencies.reconcile(request,change,new_body,compiled,previous,old_body,original)
                retargeted=tuple(assignments) if unchanged_reference_body else ()
                edits[oid]=BodyRelationEdit(relations,assignments,frozenset(),rebound=whole_substitution,
                                            retargeted_fields=('Type',) if ordered_type else retargeted)
                continue
            inherited=extension_property_states.INHERITED_MODULE_OWNER_FIELDS.get(kind)
            adopted_subsystem=kind=='Subsystem' and all(row['node'].findtext(
                    export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging')=='Adopted'
                    for row in (old,new))
            verify_inherited=bool(inherited) or adopted_subsystem
            compare_picture=kind in native_picture.DECLARATION_SLOTS and any(
                declares_picture_reference(row['node']) for row in (old,new))
            old_fields=verify_fields(old_index,old,old_body,body_files[oid][0],allow_inherited=verify_inherited,
                                     compare_picture=compare_picture)
            new_fields=verify_fields(new_index,new,new_body,body_files[oid][1],allow_inherited=verify_inherited,
                                     compare_picture=compare_picture)
            changed={field for field in old_fields if old_fields[field]!=new_fields[field]}
            if inherited in changed and any(row['node'].findtext(
                    export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging')=='Adopted'
                    for row in (old,new)):
                raise ValueError(f'Adopted {kind} changed its inherited {inherited}: {oid}')
            if not changed:
                continue
            type_property=native_object_reader.declaration_type_property(kind)
            retargeted_fields=()
            if unchanged_reference_body:
                verify_reference_retargets(oid,kind,changed-{type_property},old_fields,new_fields,reference_pairs)
                if type_property in changed:
                    verify_type_substitution(old,body_files[oid][0],old_fields[type_property],new_fields[type_property],
                                             (old_index,new_index),replacements,field=type_property)
                retargeted_fields=tuple(sorted(changed))
            source_refs={value for field in ('Content','Use','RegisteredDocuments','Documents','RegisterRecords','BaseCalculationTypes','InlineReferences')
                         if field!='Content' or kind!='CommonAttribute' for value in old_fields.get(field,())}
            source_refs.update(old_fields[field] for field in ('Group','Location') if field in old_fields)
            source_refs.update(old_fields[field][0] for field in QUALIFIED_REFERENCES if field in old_fields)
            exact_roles={}
            if kind=='CommonAttribute':
                exact_roles=common_attribute_references.roles(native.Parser(old_body.decode('utf-8-sig')).documents())
                source_refs.update(exact_roles)
            if type_property in old_fields:
                source_refs.update(old_fields[type_property][1])
            source_refs-={oid,native.ZERO}|STANDARD_COMMAND_GROUPS
            owners={compiled_dependencies.identity_owner(old_index,value) for value in source_refs}
            if not owners<=previous.keys():
                raise ValueError(f'Extension {kind} relations differ from their verified source: {oid}')
            if (adopted_type or kind in REFERENCE_KINDS|TYPE_KINDS) and any(
                    previous[owner]!=exact_roles.get(owner,0) for owner in owners):
                raise ValueError(f'Extension {kind} reference flags differ from their verified source: {oid}')
            previous_streams,target_streams=(
                {oid+suffix:records[oid+suffix] for suffix in native_streams.routes(kind) if oid+suffix in records}
                for records in (original,compiled))
            relations=compiled_dependencies.reconcile(request,change,new_body,target_streams,previous,old_body,previous_streams)
            assignments={field:(old_fields[field],new_fields[field]) for field in changed&{'Group'}}
            edits[oid]=BodyRelationEdit(relations,assignments,frozenset(changed-assignments.keys()-{'InlineReferences'}),
                                        retargeted_fields=retargeted_fields)
    return edits,objects


def value_redirects(source, image, original, target, old, new):
    """Resolve same-name enum and predefined replacements for bodies and streams."""
    redirects=extension_properties.enum_redirects(old,new)
    providers={}
    for oid in old.keys() & new.keys():
        prior,current=old[oid],new[oid]
        if (prior['kind'] not in native_predefined_reader.FAMILIES
                or any(prior[field]!=current[field] for field in ('kind','name','path','parent_id'))
                or any(row['node'].findtext(export_xml.Q+'Properties/'+export_xml.Q+'ObjectBelonging') not in (None,'Own')
                       for row in (prior,current))):
            continue
        providers[oid]=current
    files={}
    for key,route in native_asset_owners.routes(providers,codecs={'Predefined'}).items():
        path=route['path']
        if (key in image.records and path in original
                and not configuration_inventory.file_equal(path,original,target)):
            files[path]=target.get(path)
    if not files:
        return redirects
    with extension_image.open_records(source,image) as records:
        values=predefined_rebinding.changes(old,providers,records,files,lambda _:records)
    for ref,row in values.items():
        record=providers[row['owner_id']]
        alias='cfg:'+record['kind']+'Ref.'+record['name']
        target_type=compiled_graph.generated_type_aliases(record).get(alias)
        if target_type==row['type_id']:
            redirects[ref]=((row['type_id'],row['before']),row['after'])
    return redirects
