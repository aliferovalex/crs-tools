"""Compile complete records in a scoped CFE when base loading rejects them."""
from contextlib import contextmanager
from functools import lru_cache
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.changes import chart_tabular_compile
from crs_tools.metadata import native_identity
from crs_tools.changes import compiler_type_context
from crs_tools.exports import configuration_inventory
from crs_tools.changes import extension_adopted_type
from crs_tools.changes import extension_image
from crs_tools.changes import extension_inherited_fields
from crs_tools.changes import extension_lifecycle
from crs_tools.changes import extension_member_types
from crs_tools.changes import extension_properties
from crs_tools.changes import extension_property_states
from crs_tools.changes import extension_resource_relations
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.changes import extension_data
from crs_tools.changes.extension_registration import replace_root_registrations, SUBSYSTEM_INTERFACE_STATE
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_collections
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import object_resources
from crs_tools.changes import opaque_templates
from crs_tools.changes import partial_subsystem_content
from crs_tools.runtime import platform_profiles
from crs_tools.exports.export_files import write_selected as write_files
from crs_tools.exports import scoped_cf_export
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


DECLARATION_OWNERS = extension_properties.DATA_XML_OWNERS | extension_lifecycle.FORM_OWNERS | extension_adopted_type.TYPE_OWNERS
RESOURCE_OWNERS={'CommonPicture':'Picture','BusinessProcess':'Flowchart'}
PROJECTED_ADOPTION_OWNERS={'BusinessProcess','ExchangePlan','IntegrationService','Task'}
SERVICE_ADOPTION_PROJECTION={
    'HTTPService':{'RootURL':''},
    'WebService':{'Namespace':'','XDTOPackages':'','DescriptorFileName':'ws1.1cws'},
}


def data_path(path):
    directory,_,_=path.rpartition('/')
    folder=directory.rpartition('/')[2]
    return path.endswith('.xml') and any(
        folder==metadata_structure.folder(kind) for kind in DECLARATION_OWNERS)


def input_path(path):
    for kind,codec in RESOURCE_OWNERS.items():
        if path.startswith(metadata_structure.folder(kind)+'/'):
            prefix='/Ext/'+codec
            if path.endswith(prefix+'.xml') or prefix+'/' in path:
                return True
    return data_path(path) or (path.startswith(('StyleItems/','Subsystems/'))
                               and path.count('/')==1 and path.endswith('.xml'))


def replacement_edits(source,target,old,new,root,platform):
    """Select verified standalone records whose owners keep their identities."""
    for oid in sorted(old.keys()&new.keys()):
        left,right=old[oid],new[oid]
        path,kind=right['path'],right['kind']
        if kind not in {'StyleItem','Subsystem'}|RESOURCE_OWNERS.keys()|DECLARATION_OWNERS or any(
                left[key]!=right[key] for key in ('kind','name','path','parent_id')):
            continue
        if kind=='Subsystem':
            if (right['parent_id']!=root or any(extension_lifecycle.is_own(row) for row in (left,right))
                    or configuration_inventory.file_equal(path,source,target)
                    or extension_lifecycle.collection_order(old,oid,kind)!=extension_lifecycle.collection_order(new,oid,kind)):
                continue
            declarations=(extension_properties.declaration(files[path],oid,kind,right['name'])[:2]
                          for files in (source,target))
            before,after=([name for _,_,name in partial_subsystem_content.items(tree,scopes)]
                          for tree,scopes in declarations)
            if before!=after:
                yield oid,{path},{path}
            continue
        if kind in RESOURCE_OWNERS:
            (key,route),=object_resources.routes({oid:right},codecs={RESOURCE_OWNERS[kind]}).items()
            primary=route['path']
            if primary in target and (primary in source or route['codec']=='Flowchart'):
                before,after=({file for file in files if object_resources.matches(route,file)} for files in (source,target))
                if any(not configuration_inventory.file_equal(file,source,target) for file in before|after):
                    yield key,before,after
        if kind in DECLARATION_OWNERS:
            if configuration_inventory.file_equal(path,source,target):
                continue
            (_,old_scopes,old_node),(_,new_scopes,new_node)=(extension_properties.declaration(files[path],oid,kind,right['name'])
                                                          for files in (source,target))
            parent=right['parent_id']
            if not all(extension_lifecycle.is_own(row) for row in (left,right)):
                groups=extension_properties.editable_inline_data(kind,old_node,new_node)
                if parent==root and (extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes,
                                                                       groups=groups)
                        or kind in extension_adopted_type.TYPE_OWNERS
                        and extension_adopted_type.changed(old_node,new_node,old_scopes,new_scopes)):
                    yield oid,{path},{path}
                continue
            if parent!=root and not all(extension_lifecycle.is_own_child_owner(records,parent,root,kind)
                                        for records in (old,new)):
                continue
            data_edit=extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes)
            default_edit=(kind in extension_lifecycle.FORM_OWNERS
                    and extension_lifecycle.collection_order(old,oid,'Form')==extension_lifecycle.collection_order(new,oid,'Form')
                    and extension_lifecycle.owner_form_roles(left,old)!=extension_lifecycle.owner_form_roles(right,new))
            q=configuration_inventory.Q
            standalone_enum=(kind=='Enum' and all(row['files']==[path]
                and all(node.tag==q+'EnumValue' for node in row['node'].findall(q+'ChildObjects/*')) for row in (left,right)))
            reference_edit=extension_properties.changed_reference_fields(kind,old_node,new_node,old_scopes,new_scopes)
            string_slots=(extension_properties.data_layout(kind,platform).get('string_slots',{})
                          if kind in extension_properties.STRING_PROPERTY_OWNERS else {})
            string_edit=any(old_node.findtext(field)!=new_node.findtext(field)
                            for field in (q+'Properties/'+q+name for name in string_slots))
            if data_edit or default_edit or standalone_enum or reference_edit or string_edit:
                yield oid,{path},{path}
            continue
        if kind=='StyleItem':
            if configuration_inventory.file_equal(path,source,target):
                continue
            colors=[]
            for files in (source,target):
                _,scopes,node=extension_properties.declaration(files[path],oid,kind,right['name'])
                colors.append(extension_properties.literal_style_color(node,scopes))
            if all(colors) and colors[0]!=colors[1]:
                yield oid,{path},{path}
            continue


def new_inherited_declarations(target,existing):
    q=configuration_inventory.Q
    folders={metadata_structure.folder(kind):kind for kind in
             PROJECTED_ADOPTION_OWNERS|SERVICE_ADOPTION_PROJECTION.keys()|extension_adopted_type.FIRST_TYPE_OWNERS
             |{'Catalog','Document','Report','DataProcessor'}}
    for path in target:
        kind=folders.get(path.partition('/')[0])
        if kind is None or path.count('/')!=1 or not path.endswith('.xml'):
            continue
        raw=target[path]
        if b'Adopted' not in raw:
            continue
        xml_compare.document(raw.decode('utf-8-sig'))
        tree=ET.fromstring(raw)
        if tree.tag!=q+'MetaDataObject' or len(tree)!=1 or tree[0].tag!=q+kind:
            raise ValueError('Invalid '+kind+' declaration: '+path)
        node=tree[0]
        if node.findtext(q+'Properties/'+q+'ObjectBelonging')!='Adopted':
            continue
        oid=native_identity.identifier(node.get('uuid'))
        if oid in existing:
            continue
        bindings=extension_lifecycle.adoption_bindings(dict(node=node,id=oid))
        if kind in SERVICE_ADOPTION_PROJECTION.keys()|extension_adopted_type.FIRST_TYPE_OWNERS:
            if bindings.keys()!={oid}:
                continue
        elif kind not in {'ExchangePlan','Task'} and len(bindings)==1:
            continue
        name=Path(path).stem
        if node.findtext(q+'Properties/'+q+'Name')!=name:
            raise ValueError(kind+' declaration differs from its path: '+path)
        yield path,tree,oid,bindings,name,kind


def bound_inline_declarations(main,target,bindings):
    """Match only entries in the immediate collection of a verified owner."""
    q=configuration_inventory.Q
    children=q+'ChildObjects/'
    kinds=extension_inherited_fields.inherited_data_groups(main.tag.removeprefix(q))
    for kind in kinds:
        left={entry.get('uuid'):entry for entry in main.findall(children+q+kind)}
        for entry in target.findall(children+q+kind):
            oid=entry.get('uuid')
            if oid not in bindings:
                continue
            inherited=left.get(bindings[oid])
            if (inherited is None or inherited.findtext(q+'Properties/'+q+'Name')!=
                    entry.findtext(q+'Properties/'+q+'Name')):
                raise ValueError('Main CF does not register the adopted '+kind+' under its declared owner: '+oid)
            yield inherited,entry
            if kind=='TabularSection':
                yield from bound_inline_declarations(inherited,entry,bindings)


def project_inherited_declarations(original,main,raw,target,bindings,*,project_owner):
    """Give the compiler complete properties while keeping target declarations and UUIDs."""
    q=configuration_inventory.Q
    owner=target[0].get('uuid')
    pairs=list(bound_inline_declarations(main[0],target[0],bindings))
    if ({entry.get('uuid') for _,entry in pairs}!=bindings.keys()-{owner}
            or len(set(bindings.values()))!=len(bindings)):
        raise ValueError('Unsupported first adoption bindings: '+owner)
    if project_owner:
        pairs.insert(0,(main[0],target[0]))
    fields=('Name','Synonym','Comment')
    selections=[]
    main_nodes=set()
    target_nodes=set()
    for inherited,entry in pairs:
        old,new=(node.find(q+'Properties') for node in (inherited,entry))
        if old is None or new is None or old.find(q+'Name') is None or new.find(q+'Name') is None:
            raise ValueError('Missing inherited declaration properties: '+entry.get('uuid'))
        selected=[(previous,new.find(q+field)) for field in fields
                  if (previous:=old.find(q+field)) is not None
                  and (entry is target[0] or new.find(q+field) is not None)]
        # An adopted channel keeps the external name but has default local processing fields.
        defaults={old.find(q+field):(f'<{field}>{value}</{field}>' if value else f'<{field}/>').encode()
                  for field,value in extension_inherited_fields.INLINE_ADOPTION_DEFAULTS.get(entry.tag.removeprefix(q),{}).items()}
        if None in defaults:
            raise ValueError('Incomplete inherited channel properties: '+entry.get('uuid'))
        main_nodes.update([old,*(left for left,_ in selected)])
        main_nodes.update(defaults)
        target_nodes.update([new,*(right for _,right in selected if right is not None)])
        omitted=[]
        if entry.tag in {q+'Attribute',q+'AddressingAttribute'}:
            internal=entry.find(q+'InternalInfo')
            states=extension_adopted_type.state_nodes(entry) if entry.tag==q+'Attribute' else ()
            # Type states are applied on the registered native row after compilation.
            if (internal is not None and len(internal)==len(states) and not internal.attrib
                    and not (internal.text or '').strip() and all(not (node.tail or '').strip() for node in states)):
                omitted.append(internal)
            else:
                omitted.extend(states)
        target_nodes.update(omitted)
        selections.append((old,new,selected,omitted,defaults))
    main_spans=xml_compare.element_spans(original,main,main_nodes)
    target_spans=xml_compare.element_spans(raw,target,target_nodes)
    edits=[]
    for old,new,selected,omitted,defaults in selections:
        start,end=main_spans[old]
        properties=original[start:end]
        replacements={first:raw[slice(*target_spans[second])] if second is not None else b'' for first,second in selected}
        replacements.update(defaults)
        for left,right,value in sorted([(*main_spans[node],value) for node,value in replacements.items()],reverse=True):
            properties=properties[:left-start]+value+properties[right-start:]
        edits.append((*target_spans[new],properties))
        edits.extend((*target_spans[node],b'') for node in omitted)
    for start,end,value in sorted(edits,reverse=True):
        raw=raw[:start]+value+raw[end:]
    return raw


def project_service_declaration(raw,tree,kind,path):
    """Give ibcmd the verified neutral fields of a new inherited service."""
    q=configuration_inventory.Q
    node=tree[0]
    props=node.find(q+'Properties')
    removed={field for name in ('ObjectBelonging','ExtendedConfigurationObject')
             for field in props.findall(q+name)}
    internal=node.find(q+'InternalInfo')
    if internal is not None and not (internal.attrib or len(internal) or (internal.text or '').strip()):
        removed.add(internal)
    fields={**SERVICE_ADOPTION_PROJECTION[kind],'ReuseSessions':'AutoUse','SessionMaxAge':'20'}
    elements=''.join(f'<{name}>{value}</{name}>' if value else f'<{name}/>'
                     for name,value in fields.items() if props.find(q+name) is None).encode('utf-8')
    spans=xml_compare.element_spans(raw,tree,removed|{props})
    edits=[(*spans[field],b'') for field in removed]
    if elements:
        start,end=spans[props]
        at=raw.rfind(b'</',start,end)
        if at<0:
            raise ValueError('Expected service properties in '+path)
        edits.append((at,at,elements))
    for start,end,value in sorted(edits,reverse=True):
        raw=raw[:start]+value+raw[end:]
    return raw


def project_typed_adoption(raw,kind,name,platform):
    """Compile an own declaration with the witnessed inherited placeholders."""
    q=configuration_inventory.Q
    tree,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    node=tree[0]
    props=node.find(q+'Properties')
    states=extension_adopted_type.state_nodes(node)
    internal=node.find(q+'InternalInfo')
    removed={field for property_name in ('ObjectBelonging','ExtendedConfigurationObject','Type','DataSeparation')
             for field in props.findall(q+property_name)}
    if internal is not None and set(internal)==set(states) and not internal.attrib and not (internal.text or '').strip():
        removed.add(internal)
    else:
        removed.update(states)

    empty_type='<Type><v8:Type>xs:string</v8:Type><v8:StringQualifiers><v8:Length>10</v8:Length>' \
               '<v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers></Type>'
    if kind=='CommonAttribute':
        fields={
            'PasswordMode':'false','Format':'','EditFormat':'','ToolTip':'','MarkNegatives':'false','Mask':'',
            'MultiLine':'false','ExtendedEdit':'false','MinValue':'','MaxValue':'','FillFromFillingValue':'false',
            'FillValue':'','FillChecking':'DontCheck','ChoiceFoldersAndItems':'Items','ChoiceParameterLinks':'',
            'ChoiceParameters':'','QuickChoice':'Auto','CreateOnInput':'Auto','ChoiceForm':'','LinkByType':'',
            'ChoiceHistoryOnInput':'Auto','Content':'','AutoUse':'DontUse',
            'DataSeparation':extension_adopted_type.declared_separation(node) or 'DontUse',
            'SeparatedDataUse':'Independently','DataSeparationValue':'','DataSeparationUse':'','ConditionalSeparation':'',
            'UsersSeparation':'DontUse','AuthenticationSeparation':'DontUse','ConfigurationExtensionsSeparation':'DontUse',
            'Indexing':'DontIndex','FullTextSearch':'Use','DataHistory':'Use',
        }
        xml={'MinValue':'<MinValue xsi:nil="true"/>','MaxValue':'<MaxValue xsi:nil="true"/>',
             'FillValue':'<FillValue xsi:type="xs:string"/>'}
        elements=[empty_type]
    else:
        fields=native_object_profiles.layout('ChartOfCharacteristicType',platform)['defaults']
        path='ChartOfCharacteristicTypes.'+escape(name)+'.StandardAttribute.'
        fields_by_name=''.join(f'<xr:Field>{path}{field}</xr:Field>' for field in ('Description','Code'))
        xml={}
        elements=[]
    for field,value in fields.items():
        if kind=='ChartOfCharacteristicTypes':
            if field=='Hierarchical':
                elements.append(empty_type)
            if field=='CreateOnInput' and props.find(q+'InputByString') is None:
                elements.append('<InputByString>'+fields_by_name+'</InputByString>')
        prior=props.find(q+field)
        if prior is None or prior in removed:
            elements.append(xml.get(field) or (f'<{field}>{escape(value)}</{field}>' if value else f'<{field}/>'))
    # Readable property prefixes are canonical in the form emitted by ibcmd.
    aliases={'v8':xml_namespaces.CORE,'xr':xml_namespaces.READABLE,
             'xs':'http://www.w3.org/2001/XMLSchema','xsi':'http://www.w3.org/2001/XMLSchema-instance'}
    active=xml_namespaces.context(scopes,props)
    if active.get('')!=xml_namespaces.MD:
        elements=[re.sub(r'^(<[^ >/]+)',lambda tag:tag.group()+f' xmlns="{xml_namespaces.MD}"',element,count=1)
                  for element in elements]
    for prefix,uri in aliases.items():
        if active.get(prefix)!=uri:
            elements=[re.sub(r'^(<[^ >/]+)',lambda tag:tag.group()+f' xmlns:{prefix}="{uri}"',element,count=1)
                      if prefix+':' in element else element for element in elements]
    spans=xml_compare.element_spans(raw,tree,removed|{props})
    start,end=spans[props]
    closing=raw.rfind(b'</',start,end)
    if closing<0:
        raise ValueError('Expected adopted type owner properties: '+name)
    edits=[(*spans[field],b'') for field in removed]
    edits.append((closing,closing,''.join(elements).encode('utf-8')))
    for start,end,value in sorted(edits,reverse=True):
        raw=raw[:start]+value+raw[end:]
    return raw


def compile_inherited_declarations(compiler,source,target,platform,main_cf,declarations,compile_remainder,*,compiler_factory):
    """Compile new adopted declarations using their verified main CF properties."""
    projected={}
    fields={}
    pattern_inputs={}
    typed={}
    for path,tree,oid,bindings,name,kind in declarations:
        base=bindings[oid]
        if kind in extension_adopted_type.FIRST_TYPE_OWNERS:
            main=native.Parser(main_cf.body(base,kind).decode('utf-8-sig')).documents()
            native_identity.common_identity(main,base,name)
            _,scopes,node=extension_properties.declaration(target[path],oid,kind,name)
            typed[oid]=main,node
            pattern_inputs.update(extension_adopted_type.pattern_declarations(oid,node,scopes))
            projected[path]=project_typed_adoption(target[path],kind,name,platform)
            continue
        if kind in SERVICE_ADOPTION_PROJECTION:
            document=native.Parser(main_cf.body(base,kind).decode('utf-8-sig')).documents()
            native_identity.common_identity(document,base,name)
            projected[path]=project_service_declaration(target[path],tree,kind,path)
            continue
        main=scoped_cf_export.selected(compiler.executable,platform,main_cf.scoped_members(base,kind),
                                      base,(),{'collections':{}},{},kind=kind,definition=path,expected_name=name,
                                      compiler_factory=compiler_factory)
        original=main[path]
        main_tree,_,_=extension_properties.declaration(original,base,kind,name)
        if extension_member_types.explicit_types(tree[0]):
            _,scopes,node=extension_properties.declaration(target[path],oid,kind,name)
            fields[oid]=extension_member_types.explicit_types(node)
            pattern_inputs.update(extension_member_types.pattern_declarations(oid,fields[oid],scopes,platform))
        projected[path]=project_inherited_declarations(
            original,main_tree,target[path],tree,bindings,project_owner=kind in PROJECTED_ADOPTION_OWNERS)
    directory=compiler.work/'inherited-declarations'
    write_files(directory,target,target.keys()-projected.keys())
    write_files(directory,projected,projected.keys())
    compiled=compiler.work/'compiled-inherited-declarations.cfe'
    image=compile_remainder(source,directory,compiled)
    patterns={}
    if pattern_inputs:
        @lru_cache(maxsize=1)
        def type_inventory():
            return configuration_inventory.inventory(target.base,file_backed=True,files=target)[2]

        context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'first-adopted-member-types')
        patterns=compiler_type_context.compile_patterns(
            compiler,context,type_inventory,pattern_inputs,platform,label='Adopted type')
        extension_member_types.verify_added_type_ids(patterns,type_inventory,main_cf)
    updates={}
    with extension_image.open_records(compiled,image) as records:
        for _,_,oid,bindings,name,kind in declarations:
            base=bindings[oid]
            body=records[oid]
            if kind in PROJECTED_ADOPTION_OWNERS|SERVICE_ADOPTION_PROJECTION.keys()|extension_adopted_type.FIRST_TYPE_OWNERS:
                docs=native.Parser(body.decode('utf-8-sig')).documents()
                common=native_identity.common_identity(docs,oid,name)
                render_body=native.matching_body_writer(body,docs)
                extension_property_states.register_adoption(common,base,{
                    extension_property_states.FORM_OWNER_ADOPTION_STATE:3,
                    extension_property_states.BASE_OBJECT_STATE:2})
                if kind in SERVICE_ADOPTION_PROJECTION or kind=='IntegrationService' or oid in typed:
                    body=render_body(docs)
                else:
                    body=extension_inherited_fields.restore(main_cf,body,oid,base,docs,common,platform,kind)
            if len(bindings)>1:
                body=extension_inherited_fields.adopt_inline_data(main_cf,body,oid,base,kind,bindings)
            if oid in fields:
                body=extension_member_types.install_first(body,kind,platform,fields[oid],patterns,oid)
            if oid in typed:
                main,node=typed[oid]
                checked,added=(patterns.get(oid+suffix) for suffix in ('Check','Extend'))
                extension_adopted_type.verify_first_adoption(main,base,kind,checked,added,node,platform)
                body=extension_adopted_type.install(body,dict(id=oid,kind=kind,name=name),node,checked,added,platform)
            updates[oid]=body
    result=compiler.work/'adopted-inherited-declarations.cfe'
    extension_image.install_records(compiled,image,result,updates)
    return result


def adopted_template_declarations(target):
    """Find supported whole declarations of adopted templates."""
    q=configuration_inventory.Q
    for path in target:
        parent=path.rpartition('/')[0]
        if not path.endswith('.xml') or not (parent=='CommonTemplates' or parent.endswith('/Templates')):
            continue
        raw=target[path]
        if b'Adopted' not in raw:
            continue
        xml_compare.document(raw.decode('utf-8-sig'))
        root=ET.fromstring(raw)
        if root.tag!=q+'MetaDataObject' or len(root)!=1:
            continue
        node=root[0]
        kind=node.tag.removeprefix(q)
        properties=node.find(q+'Properties')
        if (kind in extension_property_states.TEMPLATE_OWNERS and properties is not None
                and properties.findtext(q+'ObjectBelonging')=='Adopted'
                and properties.findtext(q+'TemplateType') in extension_resource_relations.TEMPLATE_TYPES):
            yield path,root,kind,properties


def retained_adopted_templates(source,image,declarations):
    """Find whole resources whose template declarations retain native adoption."""
    templates={}
    q=configuration_inventory.Q
    with extension_image.open_records(source,image) as records:
        for path,root,kind,properties in declarations:
            oid=root[0].get('uuid')
            if oid not in image.records:
                continue
            template_type=properties.findtext(q+'TemplateType')
            name=properties.findtext(q+'Name')
            body=records[oid]
            state=extension_property_states.native_state(body,oid)
            if state is None or native.val(state[1][2])!=name:
                continue
            bound=opaque_templates.native_route(oid,kind,name,path,body)
            if bound is None or bound[1]['template_type']!=template_type:
                continue
            key,route=bound
            templates[key]=route
    return templates


def compile_new_adopted_templates(compiler,source,target,platform,declarations,compile_remainder):
    """Compile new registrations and their complete resources using the ordinary XML compiler."""
    _,_,inventory,configuration=configuration_inventory.inventory(target.base,file_backed=True,files=target)
    root=configuration['id']
    q=configuration_inventory.Q
    new={}
    projected={}
    for path,xml,kind,properties in declarations:
        oid=xml[0].get('uuid')
        record=inventory[oid]
        if record['path']!=path or record['kind']!=kind:
            raise ValueError('New adopted template differs from its registered declaration: '+path)
        new[oid]=record
        fields=properties.findall(q+'ObjectBelonging')+properties.findall(q+'ExtendedConfigurationObject')
        states=extension_property_states.state_nodes(xml[0],kind)
        internal=xml[0].find(q+'InternalInfo')
        if (internal is not None and not internal.attrib and set(internal)==set(states)
                and not any((value or '').strip() for value in (internal.text,*(node.tail for node in internal)))):
            fields.append(internal)
            states={}
        projected[path]=extension_property_states.without_xml_states(target[path],xml,states,fields)
    routes=object_resources.routes(new,codecs={'Template'})
    if {route['owner_id'] for route in routes.values()}!=new.keys():
        raise ValueError('New adopted template has no verified resource route')
    assets={}
    resource_paths=set()
    for key,route in routes.items():
        names={path for path in new[route['owner_id']]['files'] if object_resources.matches(route,path)}
        if names:
            if route['path'] not in names:
                raise ValueError('New adopted template requires its whole primary resource: '+route['path'])
            assets[key]=route,names
            resource_paths.update(names)
    directory=compiler.work/'new-adopted-template-registrations'
    write_files(directory,target,target.keys()-resource_paths-projected.keys())
    write_files(directory,projected,projected.keys())
    compiled=compiler.work/'ordinary-template-registrations.cfe'
    image=compile_remainder(source,directory,compiled)
    updates={}
    with extension_image.open_records(compiled,image) as records:
        for key,route in routes.items():
            oid=route['owner_id']
            record=new[oid]
            parent=record['parent_id']
            _,members,_=native_collections.groups(records[parent],parent,inventory[parent]['kind'],platform,include_extension=True)
            if key in records or oid not in members.get(bound_class_id(record,inventory),()):
                raise ValueError('Compiled template registration or resource inventory differs from the target: '+oid)
            updates[oid]=extension_property_states.adopt_template(record,records[oid],key in assets,platform)
        updates.update(compile_template_assets(compiler,platform,'first-adoption',root,records[root],inventory,target,assets))
    output=compiler.work/'new-adopted-templates.cfe'
    extension_image.install_records(compiled,image,output,updates)
    return output


def compile_adopted_templates(compiler,source,image,target,platform,templates,export_target,compile_remainder):
    """Compile the whole assets and preserve the original CFE adoption bindings."""
    from crs_tools.changes.graphical_picture_references import retarget_native

    previous,report=export_target(compiler,source,platform,compiler.work/'template-origin')
    all_paths=previous.keys()|target.keys()
    definitions={route['definition'].removesuffix('.xml'):key for key,route in templates.items()}
    resources={key:{route['path']} for key,route in templates.items()}
    for path in all_paths:
        owner,separator,_=path.rpartition('/Ext/')
        if separator and owner in definitions:
            key=definitions[owner]
            if object_resources.matches(templates[key],path):
                resources[key].add(path)
    paths={route['definition'] for route in templates.values()}.union(*resources.values())
    remaining=any(not configuration_inventory.file_equal(path,previous,target) for path in all_paths-paths)
    old,new=(configuration_inventory.inventory(files.base,files=files)[2] for files in (previous,target))
    root=image.manifest.root_id
    updates,omitted,projected_bodies={},set(),{}
    retained=set()
    graphical=set(report.get('recovered_graphical_pictures',{}))&templates.keys()
    new_pictures={row['name']:oid for oid,row in new.items() if row['kind']=='CommonPicture'}
    replacement_pictures={oid:(new_pictures[row['name']],'CommonPicture.'+row['name'])
                          for oid,row in old.items() if row['kind']=='CommonPicture' and oid not in new
                          and row['name'] in new_pictures}
    source_assets,target_assets={},{}
    with extension_image.open_records(source,image) as records:
        root_body=records[root]
        for key,route in templates.items():
            oid,path=route['owner_id'],route['path']
            before,after=old[oid],new[oid]
            if any(before[field]!=after[field] for field in ('kind','name','path','parent_id')):
                return None
            parent=before['parent_id']
            _,members,_=native_collections.groups(records[parent],parent,old[parent]['kind'],platform,include_extension=True)
            if oid not in members.get(metadata_identifiers.class_id(before['kind']),()):
                raise ValueError('Adopted template is absent from its native owner collection: '+oid)
            body=records[oid]
            old_present,new_present=key in records,path in target
            source_paths,target_paths=(resources[key]&files.keys() for files in (previous,target))
            if old_present!=(path in previous) or (target_paths and not new_present) or (source_paths and not old_present):
                raise ValueError('Adopted template companion files require their primary resource: '+path)
            previous_binding=extension_property_states.verify_template_override(before,body,old_present,platform)
            updated=body
            if old_present!=new_present:
                _,common,_,_=extension_property_states.native_state(body,oid,before['name'])
                template_state=extension_property_states.STATE_IDS['Template']
                flag,=(flag for identity,flag in zip(common[7:-2:2],common[8:-2:2])
                       if native.val(identity)==template_state)
                updated=splice(body,body.decode('utf-8-sig'),
                    [(flag.start,flag.start+1,'3' if new_present else '0')])
                updates[oid]=updated
            if (previous_binding is None or extension_property_states.verify_template_override(
                    after,updated,new_present,platform)!=previous_binding):
                raise ValueError('Adopted template override changed its adoption binding: '+oid)
            definition=before['path']
            masked=extension_property_states.mask_verified_edit((previous[definition],target[definition]),
                                                                (body,updated),oid,before['name'],before['kind'])
            declarations=(previous[definition],target[definition])
            comparable=masked[:2] if masked else declarations
            if not xml_compare.file_equal(definition,*comparable):
                try:
                    extension_properties.changes(*comparable,oid,before['name'],before['kind'],())
                except ValueError:
                    return None
                donor=opaque_templates.compile_common_properties(compiler,compiler.work/('template-properties-'+oid),
                    platform,root,root_body,after)
                updated=extension_properties.transfer_common_properties(
                    updated,donor,*declarations,oid,before['kind'],before['name'])
                extension_properties.verify(*declarations,body,updated,oid,before['name'],before['kind'],platform)
                updates[oid]=updated
            if remaining:
                request=extension_property_states.PropertyProjection(definition,extension_property_states.STATE_IDS['Template'])
                proof=extension_property_states.projection(oid,request,body)
                if proof is None:
                    return None
                projected_bodies[oid]=proof[0]
            if all(configuration_inventory.file_equal(item,previous,target) for item in resources[key]):
                if old_present and route['template_type']=='GraphicalSchema' and replacement_pictures:
                    replacement,pairs=retarget_native(records[key],replacement_pictures)
                    if pairs:
                        updates[key]=replacement
                        graphical.add(key)
                if key in graphical and key not in updates:
                    retained.add(key)
                continue
            if old_present:
                source_assets[key]=route,source_paths
            if new_present:
                target_assets[key]=route,target_paths
            else:
                omitted.add(key)
        compiled=compile_template_assets(compiler,platform,'source',root,root_body,old,previous,source_assets)
        for key,raw in compiled.items():
            route,_=source_assets[key]
            if not object_resources.source_values_equal(route,records[key],raw):
                raise ValueError('Compiled source differs from the native adopted template resource: '+route['path'])

    def compile_target_assets(target_root):
        return compile_template_assets(compiler,platform,'target',root,target_root,new,target,target_assets)

    output=compiler.work/'template-overrides.cfe'
    if remaining:
        deferred_streams={key for key,(route,_) in source_assets.items()
                          if route['template_type'] in extension_resource_relations.STRUCTURED_TEMPLATES}
        compile_with_template_projection(compiler,source,image,target,platform,paths,projected_bodies,
                                         updates,omitted,output,export_target,deferred_streams|graphical,retained,
                                         compile_target_assets,compile_remainder)
    elif updates or omitted or target_assets:
        extension_image.install_records(source,image,output,{**updates,**compile_target_assets(root_body)},omitted=omitted)
    else:
        return source
    return output


def compile_template_assets(compiler,platform,label,root,root_body,inventory,files,assets):
    """Compile whole assets with the declaration closure of their own revision."""
    root_definition=dict(definition=None,parent_id=native.ZERO,class_id=metadata_identifiers.class_id('Configuration'))
    basic={root:root_definition}
    structured=extension_resource_relations.STRUCTURED_TEMPLATES
    with_dependencies={}
    if any(route['template_type'] in structured for route,_ in assets.values()):
        with_dependencies={oid:dict(definition=row,parent_id=row['parent_id'],
                                   class_id=bound_class_id(row,inventory))
                           for oid,row in inventory.items() if oid!=root}
        with_dependencies[root]=root_definition
    entries=template_picture_entries(inventory,files,assets)
    result={}
    for key,(route,names) in assets.items():
        oid,path=route['owner_id'],route['path']
        context=with_dependencies if route['template_type'] in structured else basic
        owner=dict(definition=None,parent_id=root,class_id=metadata_identifiers.class_id('CommonTemplate'))
        data=dict(root_id=root,objects={**context,oid:owner},entries=entries)
        compiled=opaque_templates.bootstrap(compiler,compiler.work/(label+'-template-'+oid),platform,
            files.base,None,data,root_body,key,route,{item:files[item] for item in names},path,
            original_root=root_body,available_files=files,include_extension=True)
        result[key]=compiled[key]
    return result


def template_picture_entries(inventory,files,assets):
    """Provide the complete named-picture bundles requested by the compiler."""
    from crs_tools.changes import native_picture
    from crs_tools.changes import xml_metadata_references

    names=set()
    for route,_ in assets.values():
        if route['template_type']=='GraphicalSchema':
            refs,_=xml_metadata_references.read(files[route['path']].decode('utf-8-sig'))
            names.update(name.removeprefix('CommonPicture.') for name,kind in refs if kind=='PictureReference')
    if not names:
        return {}
    pictures={oid:row for oid,row in inventory.items() if row['kind']=='CommonPicture' and row['name'] in names}
    entries={}
    for key,route in object_resources.routes(pictures,codecs={'Picture'}).items():
        primary=route['path']
        if primary in files:
            filename,_,_=native_picture.declaration(files[primary])
            attachment=primary.removesuffix('.xml')+'/'+filename
            if attachment not in files:
                raise ValueError('Missing picture file in the template compilation context: '+attachment)
            entries[key]=dict(outputs=[primary,attachment])
    return entries


def compile_with_flowchart_pictures(compiler,source,image,original,target,output,platform,source_paths,*,compile_target,report):
    """Keep known picture references readable throughout a complete CFE load."""
    from crs_tools.changes import graphical_picture_references as pictures

    original_view=original.select(original.keys())
    target_view=target.select(target.keys())
    projected={}
    root=image.manifest.root_id
    with extension_image.open_records(source,image) as records:
        for key,path in source_paths.items():
            raw=records[key]
            providers=pictures.registered_pictures(raw,records,root,platform)
            replacement,proof=pictures.project_native(raw,providers)
            xml,expected=pictures.project_xml(original[path],{name:oid for oid,name in providers.items()})
            if not proof or proof!=expected:
                raise ValueError('Stored flowchart picture differs from its verified export: '+path)
            projected[key]=replacement
            original_view[path]=xml

    inventory=configuration_inventory.inventory(target.base,file_backed=True,files=target)[2]
    routes=object_resources.routes(inventory,codecs={'Flowchart'})
    providers={'CommonPicture.'+row['name']:oid for oid,row in inventory.items() if row['kind']=='CommonPicture'}
    target_proofs={}
    for key,route in routes.items():
        path=route['path']
        if path not in target:
            continue
        xml,proof=pictures.project_xml(target[path],providers)
        if proof:
            target_view[path]=xml
            target_proofs[key]=proof

    with TemporaryDirectory(prefix='cfe-flowchart-pictures-',dir=compiler.work) as temporary:
        work=Path(temporary)
        base_path=work/'projected.cfe'
        base=extension_image.install_records(source,image,base_path,projected)
        directory=work/'target'
        write_files(directory,target_view,target_view.keys())
        candidate=work/'compiled.cfe'
        with compiler.with_base(base_path) as overlay:
            try:
                compile_target(overlay,directory,candidate,platform,original=original_view,source_image=base,report=report)
            except CompilationRejected as error:
                if candidate.exists():
                    raise
                if error.codes=={'no_changes'}:
                    if original_view.keys()!=target_view.keys() or any(
                            not configuration_inventory.file_equal(path,original_view,target_view) for path in target_view):
                        raise
                    shutil.copyfile(base_path,candidate)
                elif error.codes=={'load_failed'} and 'Ext/Flowchart.xml' in str(error):
                    # The stock loader can verify an existing stream after a scoped compilation.
                    scoped=compile_replacements(overlay,original_view,target_view,platform)
                    updates={key:raw for key,raw in scoped[2].items() if key in projected} if scoped else {}
                    if not updates:
                        raise
                    staged=work/'projected-with-target-streams.cfe'
                    stage_image=extension_image.install_records(base_path,base,staged,updates)
                    with compiler.with_base(staged) as resumed:
                        try:
                            compile_target(resumed,directory,candidate,platform,source_image=stage_image)
                        except CompilationRejected as retry:
                            if retry.codes!={'no_changes'} or candidate.exists():
                                raise
                            exported=work/'verified-projection'
                            resumed.export_extension(staged,exported,platform)
                            actual=configuration_inventory.index_files(exported)
                            if actual.keys()!=target_view.keys() or any(
                                    not configuration_inventory.file_equal(path,actual,target_view) for path in actual):
                                raise
                            shutil.copyfile(staged,candidate)
                else:
                    raise
        after=extension_image.read(candidate)
        replacements={}
        retained=set()
        with extension_image.open_records(candidate,after) as compiled, extension_image.open_records(source,image) as records:
            for key,proof in target_proofs.items():
                if key not in compiled:
                    raise ValueError('Compiled CFE omitted the verified flowchart: '+key)
                raw=pictures.restore_native(compiled[key],proof)
                if key in records and raw==records[key]:
                    if image.records[key]!=after.records[key]:
                        retained.add(key)
                else:
                    replacements[key]=raw
        if retained or replacements:
            extension_image.restore_packed(source,image,candidate,after,retained,output,replacements=replacements)
        else:
            shutil.copyfile(candidate,output)


def compile_with_template_projection(compiler,source,image,target,platform,paths,bodies,
                                     updates,omitted,output,export_target,deferred_streams,retained_streams,
                                     compile_target_assets,compile_remainder):
    """Check that the compiler preserved each projected record before restoring it."""
    work=compiler.work
    base=work/'template-projection.cfe'
    # An edited stream can still reference a provider removed by the remainder.
    projected=extension_image.install_records(source,image,base,bodies,omitted=deferred_streams)
    files,_=export_target(compiler,base,platform,work/'template-projection-export')
    directory=work/'template-projection-target'
    write_files(directory,target,target.keys()-paths)
    write_files(directory,files,files.keys()&paths)
    compiled=work/'template-projection-result.cfe'
    after=compile_remainder(base,directory,compiled,projected_templates=bodies)
    protected={key for key in projected.records.keys()|after.records.keys() if key.partition('.')[0] in bodies}
    if any(projected.records.get(key)!=after.records.get(key) for key in protected):
        raise ValueError('Compilation changed a retained projected template record')
    with extension_image.open_records(compiled,after) as records:
        updates.update(compile_target_assets(records[image.manifest.root_id]))
    storage_format=after.manifest.storage_format
    preserved={key for key in bodies.keys()-updates.keys() if image.records[key]!=after.records[key]}
    preserved.update(retained_streams)
    replacements={key:body for key,body in updates.items() if key in after.records}
    additions={key:body for key,body in updates.items() if key not in after.records}
    extension_image.restore_packed(source,image,compiled,after,preserved,output,replacements=replacements,
                                   omitted=omitted&after.records.keys(),additions=additions,storage_format=storage_format)


def project_new_subsystems(files, old, new, platform):
    """Compile new adopted branches as own declarations with the verified platform defaults."""
    updates={}
    q=configuration_inventory.Q
    xr=extension_property_states.XR
    for oid in new.keys()-old.keys():
        row=new[oid]
        if row['kind']!='Subsystem' or row['path'].count('/')!=1 or extension_lifecycle.is_own(row):
            continue
        raw=files[row['path']]
        tree,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
        node=tree[0]
        info=node.find(q+'InternalInfo')
        props=node.find(q+'Properties')
        if (props is None or info is None or len(info)!=1 or info[0].tag!=xr+'PropertyState'
                or info[0].findtext(xr+'Property')!='CommandInterface' or info[0].findtext(xr+'State')!='Extended'
                or [item.tag for item in props]!=[q+name for name in
                    ('ObjectBelonging','Name','Comment','ExtendedConfigurationObject','Content')]):
            continue
        if xml_namespaces.context(scopes,props).get('')!=xml_namespaces.MD:
            continue
        defaults=native_object_profiles.layout('Subsystem',platform)['defaults']
        fields=[f'<{key}>{escape(value)}</{key}>' if value else f'<{key}/>'
                for key,value in defaults.items() if key!='Content']
        spans=xml_compare.element_spans(raw,tree,{info,props,*props})
        belonging,name,comment,binding,content=props
        separator=raw[spans[name][1]:spans[comment][0]]
        if separator.strip():
            continue
        edits=[(spans[info][0],spans[props][0],b''),(spans[belonging][0],spans[name][0],b''),
               (spans[comment][0],spans[comment][0],b'<Synonym/>'+separator),
               (*spans[binding],separator.join(field.encode() for field in fields))]
        for start,end,value in sorted(edits,reverse=True):
            raw=raw[:start]+value+raw[end:]
        updates[oid]=row['path'],raw
    return updates


def restore_new_subsystems(source,image,output,rows,new):
    updates={}
    with extension_image.open_records(source,image) as records:
        for oid in rows:
            row=new[oid]
            binding=extension_data.adoption_bindings(row)[oid]
            docs=native.Parser(records[oid].decode('utf-8-sig')).documents()
            common=native_identity.common_identity(docs,oid,row['name'])
            flags={SUBSYSTEM_INTERFACE_STATE:3}
            if native_object_reader.subsystem_content_atoms(docs):
                flags[extension_property_states.SUBSYSTEM_COLLECTION_STATE]=3
            flags[extension_property_states.BASE_OBJECT_STATE]=2
            extension_property_states.register_adoption(common,binding,flags)
            updates[oid]=native.text_bytes(docs)
    return extension_image.install_records(source,image,output,updates)


def stage_whole_export(directory,source,target):
    unchanged={name for name in target if configuration_inventory.file_equal(name,source,target)}
    write_files(directory,source,unchanged)
    write_files(directory,target,target.keys()-unchanged)


@contextmanager
def open_bootstrapped_records(compiler,source,target,platform,prefix):
    """Compile the complete target with ibcmd and open its native records."""
    scope=compiler.work/(prefix+'-sources')
    stage_whole_export(scope,source,target)
    rebuilt=compiler.work/(prefix+'-rebuild.cfe')
    compiler.bootstrap_extension(scope,rebuilt,platform)
    with extension_image.open_records(rebuilt,extension_image.read(rebuilt)) as records:
        yield records


def compile_reordered_children(compiler, source, before, previous, target, working, candidate, platform, *, compile_target):
    old,new=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2] for files in (previous,target))
    root=before.manifest.root_id
    changed={oid for oid,record in old.items() if record['parent_id']==root and oid in new
             and record['path']==new[oid]['path'] and not configuration_inventory.file_equal(record['path'],previous,target)}
    edits=extension_lifecycle.child_permutations(old,new,changed,root)
    if not edits:
        return False
    updates={}
    order=extension_lifecycle.collection_order
    with extension_image.open_records(source,before) as original:
        for oid,classes in edits.items():
            kind=old[oid]['kind']
            body=original[oid]
            _,stored,_=native_collections.groups(body,oid,kind,platform,classes.values())
            if any(stored.get(cls)!=order(old,oid,child) for child,cls in classes.items()):
                raise ValueError('Native extension child order differs from the verified source: '+oid)
            members={child:cls for cls,ids in stored.items() for child in ids}
            target_order={cls:order(new,oid,child) for child,cls in classes.items()}
            updates[oid]=native_collections.replace_members(body,oid,kind,platform,members,target_order,{})
    base=compiler.work/'reordered-children.cfe'
    staged=extension_image.install_records(source,before,base,updates)
    with compiler.with_base(base) as overlay:
        try:
            compile_target(overlay,working,candidate,platform,source_image=staged)
        except CompilationRejected as error:
            if error.codes!={'no_changes'}:
                raise
            shutil.copyfile(base,candidate)
    return True


def compile_adopted_children(compiler,source,before,previous,target,working,candidate,platform,*,
                          tables,include_owners,compile_remainder,export_target):
    """Compile own forms and templates and update the retained native owner once."""
    from crs_tools.changes import external_form_creation
    from crs_tools.metadata.forms import native_form_roles

    old,new=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2] for files in (previous,target))
    root=before.manifest.root_id
    owners=tables & old.keys() & new.keys()
    if include_owners:
        owners.update(oid for oid in old.keys() & new.keys()
                      if old[oid]['kind'] in extension_property_states.FORM_OWNER_ADOPTION_KINDS
                      and old[oid]['parent_id']==root and not extension_lifecycle.is_own(old[oid])
                      and not configuration_inventory.file_equal(old[oid]['path'],previous,target))
    # Root owner assignments are handled by the enclosing property projection.
    roles=extension_lifecycle.form_assignment_edits(old,new,tables,root)
    updates={}
    omitted=set()
    compiled_owners=set()
    with extension_image.open_records(source,before) as original:
        for owner in sorted(owners):
            scopes=tuple(extension_lifecycle.adopted_owner_scope(inventory,owner,root,'Form') for inventory in (old,new))
            if not scopes[0] or scopes[0]!=scopes[1] or old[owner]['path']!=new[owner]['path']:
                continue
            orders={}
            additions={}
            kinds=('Form',) if owner in tables else ('Form','Template')
            for child_kind in kinds:
                prior,desired=(extension_lifecycle.collection_order(inventory,owner,child_kind) for inventory in (old,new))
                if prior==desired:
                    continue
                added=set(desired)-set(prior)
                removed=set(prior)-set(desired)
                if added&old.keys() or removed&new.keys():
                    return False
                cls=bound_class_id(dict(kind=child_kind,parent_id=owner),new)
                for inventory,keys in ((new,added),(old,removed)):
                    for key in keys:
                        row=inventory[key]
                        if (not extension_lifecycle.is_own(row) or bound_class_id(row,inventory)!=cls
                                or not external_form_creation.supports_extension_child(row)):
                            return False
                orders[cls]=desired
                additions.update(dict.fromkeys(added,cls))
                omitted.update(key for key in before.records if key.partition('.')[0] in removed)
            if not orders and owner not in roles:
                continue
            for key in sorted(additions):
                records,_=external_form_creation.compile_child(
                    compiler,root,original[root],platform,new[key],target,new,{},include_extension=True)
                if records.keys()&(before.records.keys()|updates.keys()):
                    raise ValueError('Compiled child collides with existing CFE records: '+key)
                updates.update(records)
                compiled_owners.add(key)
            children={key:bound_class_id(row,old) for key,row in old.items() if row['parent_id']==owner}
            kind=old[owner]['kind']
            body=native_collections.replace_members(original[owner],owner,kind,platform,children,orders,additions)
            if owner in roles:
                body=native_form_roles.rebind_default_forms(body,kind,owner,roles[owner])
            updates[owner]=body
    if not updates:
        return False
    staged=compiler.work/'adopted-children.cfe'
    extension_image.install_records(source,before,staged,updates,omitted=omitted,new_owners=compiled_owners)
    actual,_=export_target(compiler,staged,platform,compiler.work/'adopted-children-export')
    if actual.keys()==target.keys() and all(configuration_inventory.file_equal(path,actual,target) for path in target):
        shutil.copyfile(staged,candidate)
    else:
        compile_remainder(staged,working,candidate)
    return True


def compile_stored_children(compiler, source, before, previous, target, working, candidate, platform, *, compile_target):
    """Rebuild a verified child collection and retain all other packed entries."""
    _, _, old, _ = configuration_inventory.inventory(previous.base, file_backed=True, files=previous)
    _, _, new, root = configuration_inventory.inventory(target.base, file_backed=True, files=target)
    owners = set()
    files = set()
    branches = {'added': set(), 'removed': set()}
    for direction, selected, inventory in (('added', new.keys()-old.keys(), new),
                                           ('removed', old.keys()-new.keys(), old)):
        for oid in selected:
            row = inventory[oid]
            parent, kind = row['parent_id'], row['kind']
            if (parent == root['id'] or not extension_lifecycle.is_own(row)
                    or not all(extension_lifecycle.is_own_child_owner(records, parent, root['id'], kind)
                               for records in (old, new))):
                continue
            if any(old[parent][field] != new[parent][field] for field in ('kind', 'name', 'path', 'parent_id')):
                continue
            branches[direction].add(oid)
            owners.add(parent)
            files.update(row['files'])
    if not owners:
        return False
    files.update(old[oid]['path'] for oid in owners)
    changed = {path for path in previous.keys() | target.keys()
               if not configuration_inventory.file_equal(path, previous, target)}
    edits = changed & files
    mixed = bool(changed - edits)

    scope = compiler.work/'stored-children-sources'
    write_files(scope, previous, previous.keys() - edits)
    write_files(scope, target, target.keys() & edits)
    rebuilt = compiler.work/'stored-children.cfe'
    compiler.bootstrap_extension(scope, rebuilt, platform)
    image = extension_image.read(rebuilt)
    delta = extension_image.delta(before, image)
    for direction, ids in branches.items():
        records = set(delta[direction])
        if {key for key in records if '.' not in key} != ids or any(
                key.partition('.')[0] not in ids for key in records):
            raise ValueError('Compiled extension branch changed native records outside its child set')
    if not owners <= set(delta['changed']):
        raise ValueError('Compiled extension child collection did not update its owner')
    with extension_image.open_records(source, before) as original:
        root_body = original[root['id']]
    retained = set(delta['changed']) - owners - {root['id']}
    branch = compiler.work/'compiled-children.cfe' if mixed else candidate
    staged = extension_image.restore_packed(source, before, rebuilt, image, retained, branch, root_body=root_body)
    if mixed:
        with compiler.with_base(branch) as overlay:
            compile_target(overlay,working,candidate,platform,source_image=staged)
        actual = extension_image.read(candidate).records
        protected = owners | set(delta['added'])
        if any(actual.get(key) != staged.records[key] for key in protected) or set(delta['removed']) & actual.keys():
            raise ValueError('Extension edits overlap a compiled child collection')
    return True


def scoped_configuration(raw,root,owners):
    q=configuration_inventory.Q
    expected={(q+row['kind'],row['name']) for row in owners}
    _,_,definition=extension_properties.declaration(raw,root['id'],'Configuration',root['name'])
    children=definition.find(q+'ChildObjects')
    if children is None:
        raise ValueError('Scoped records require CFE root registrations')
    ordered=[(child.tag,child.text) for child in children if (child.tag,child.text) in expected]
    if len(ordered)!=len(expected) or set(ordered)!=expected:
        raise ValueError('Scoped record has no unique CFE root registration')
    return replace_root_registrations(raw,ordered)


def recover_chart_tables(compiler,source,target,owners,inventory,platform):
    charts=[row for row in owners if row['kind']==chart_tabular_compile.CHART]
    if not charts or not platform_profiles.legacy(platform):
        return {}
    image=extension_image.read(compiler.base)
    candidates={}
    with extension_image.open_records(compiler.base,image) as records:
        for row in charts:
            oid,name,path=(row[key] for key in ('id','name','path'))
            tree,scopes,node=extension_properties.declaration(target[path],oid,row['kind'],name)
            _,old_scopes,old_node=extension_properties.declaration(source[path],oid,row['kind'],name)
            if 'TabularSection' not in extension_properties.changed_data(row['kind'],old_node,node,old_scopes,scopes):
                continue
            candidates[oid]=tree,scopes,node.findall(chart_tabular_compile.SECTIONS),records[oid]
    if not candidates:
        return {}
    context=compiler_type_context.extension_context(source['Configuration.xml'],platform,'chart-table-context')
    return chart_tabular_compile.compile_collections(compiler,candidates,context,lambda: inventory,platform,replace_existing=True)


def recover_adopted_exchange_data(compiler,source,target,owners,inventory,platform):
    """Compile the plan's own rows in a regular CF and preserve its adopted body."""
    kind='ExchangePlan'
    candidates,names={},{}
    for row in owners:
        if row['kind']!=kind or extension_lifecycle.is_own(row):
            continue
        oid,name,path=(row[key] for key in ('id','name','path'))
        tree,scopes,node=extension_properties.declaration(target[path],oid,kind,name)
        _,old_scopes,old_node=extension_properties.declaration(source[path],oid,kind,name)
        groups=extension_properties.editable_inline_data(kind,old_node,node)
        if not extension_properties.changed_data(kind,old_node,node,old_scopes,scopes,groups=groups):
            continue
        retained=extension_properties.retained_adopted_rows(old_node,node,old_scopes,scopes,groups)
        entries=extension_properties.project_own_inline_rows(node,groups,retained)
        candidates[oid]=tree,scopes,entries
        names[oid]=name
    if not candidates:
        return {}
    context=compiler_type_context.extension_context(source['Configuration.xml'],platform,'exchange-inline-context')
    donor=chart_tabular_compile.compile_exchange_records(compiler,candidates,context,lambda:inventory,platform,names)
    baseline=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,baseline) as records:
        replacements={}
        for oid,(tree,scopes,_) in candidates.items():
            path=inventory[oid]['path']
            compiled_xml=xml_namespaces.render(tree,'',scopes).encode('utf-8')
            replacements[oid]=extension_properties.install_adopted_inline_data(
                records[oid],donor[oid],source[path],target[path],oid,kind,names[oid],platform,
                compiled_xml=compiled_xml,compiled_own=True)
    return replacements


def stage_replacements(work,source,target,edits,replacements,*,directory='without-scoped-record-edits'):
    old_files={path for key,paths,_ in edits if key in replacements for path in paths}
    new_files={path for key,_,paths in edits if key in replacements for path in paths}
    staged=work/directory
    write_files(staged,target,target.keys()-new_files)
    write_files(staged,source,old_files)
    return staged,configuration_inventory.index_files(staged),replacements


def command_type_projection(files,inventory):
    projected={}
    declarations={}
    q=configuration_inventory.Q
    kind='CommonCommand'
    field=native_object_reader.declaration_type_property(kind)
    for oid,row in inventory.items():
        if row['kind']!=kind or not extension_lifecycle.is_own(row):
            continue
        path=row['path']
        raw=files[path]
        tree,scopes,node=extension_properties.declaration(raw,oid,kind,row['name'])
        patterns=node.findall(q+'Properties/'+q+field)
        if len(patterns)!=1 or patterns[0].attrib or (patterns[0].text or '').strip():
            raise ValueError('Invalid command parameter type: '+path)
        pattern,=patterns
        if not len(pattern):
            continue
        start,end=xml_compare.element_spans(raw,tree,{pattern})[pattern]
        opening=xml_compare.XML_START_TAG.match(raw,start).end()
        projected[path]=raw[:opening-1]+b'/>'+raw[end:]
        declarations[oid]=pattern,scopes
    return projected,declarations


def replace_command_type(raw,oid,pattern,*,require_empty=False):
    text=raw.decode('utf-8-sig')
    docs=native.Parser(text).documents()
    field=native_object_reader.declaration_type_pattern(docs,oid,'CommonCommand')
    if require_empty and len(field)!=1:
        raise ValueError('Compiler changed the projected command parameter type: '+oid)
    return splice(raw,text,[(field.start,field.end,native.render(pattern))])


def compile_command_types(compiler,source,before,original,target,candidate,platform,compile_remainder,*,storage_format=None):
    """Compile full parameter types separately and keep the verified command body."""
    old,new=(configuration_inventory.inventory(files.base,files=files,file_backed=True)[2]
             for files in (original,target))
    _,previous=command_type_projection(original,old)
    projected,requested=command_type_projection(target,new)
    if not (previous or requested):
        return False
    context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'command-types')
    patterns=compiler_type_context.compile_patterns(compiler,context,lambda:new,requested,platform,
                    label='Command parameter type') if requested else {}

    with TemporaryDirectory(prefix='command-parameter-types-',dir=compiler.work) as temporary:
        work=Path(temporary)
        baseline=source
        if previous:
            empty=[native.atom('Pattern',True)]
            with extension_image.open_records(source,before) as saved:
                removed={oid:replace_command_type(saved[oid],oid,empty) for oid in previous}
            baseline=work/'source.cfe'
            extension_image.install_records(source,before,baseline,removed)
        directory=work/'xml'
        write_files(directory,target,target.keys()-projected.keys())
        write_files(directory,projected,projected.keys())
        output=work/'compiled.cfe'
        image=compile_remainder(baseline,directory,output)
        restored=set()
        updated={}
        with extension_image.open_records(output,image) as compiled, extension_image.open_records(source,before) as saved:
            for oid,pattern in patterns.items():
                body=replace_command_type(compiled[oid],oid,pattern,require_empty=True)
                if oid in saved and saved[oid]==body:
                    restored.add(oid)
                else:
                    updated[oid]=body
        if restored or updated:
            extension_image.restore_packed(source,before,output,image,restored,candidate,
                                           replacements=updated,storage_format=storage_format)
        else:
            output.replace(candidate)
    return True


def compile_adopted_types(compiler,target,inventory,owners,platform):
    adopted=[row for row in owners if extension_adopted_type.matches(row)]
    if not adopted:
        return {}
    definitions={}
    declarations={}
    for row in adopted:
        oid,name=row['id'],row['name']
        _,scopes,node=extension_properties.declaration(target[row['path']],oid,row['kind'],name)
        definitions[oid]=row,node
        declarations.update(extension_adopted_type.pattern_declarations(oid,node,scopes))
    patterns={}
    if declarations:
        context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'adopted-type')
        patterns=compiler_type_context.compile_patterns(compiler,context,lambda:inventory,declarations,platform,
                                                        label='Adopted type')
    image=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,image) as records:
        return {oid:extension_adopted_type.install(records[oid],row,node,patterns.get(oid+'Check'),patterns.get(oid+'Extend'),platform)
                for oid,(row,node) in definitions.items()}


def member_type_edits(source,target,row):
    kind,path=row['kind'],row['path']
    if kind not in extension_member_types.OWNERS or extension_lifecycle.is_own(row):
        return None
    before,after=(extension_properties.declaration(files[path],row['id'],kind,row['name']) for files in (source,target))
    changes=extension_member_types.changes(before,after)
    return (before,after,changes) if changes else None


def compile_adopted_member_types(compiler,source,target,owners,inventory,platform):
    projected={}
    declarations={}
    edits={}
    for row in owners:
        edit=member_type_edits(source,target,row)
        if not edit:
            continue
        before,after,changes=edit
        oid,kind,path=row['id'],row['kind'],row['path']
        edits[oid]=(kind,before[1],changes)
        projected[path]=extension_member_types.compiler_view(source[path],target[path],before,after,changes)
        declarations.update(extension_member_types.pattern_declarations(
            oid,{key:node for key,(_,node) in changes.items()},after[1],platform))
    if not edits:
        return {}
    directory=compiler.work/'adopted-member-types-xml'
    directory.mkdir()
    write_files(directory,target,target.keys()-projected.keys())
    write_files(directory,projected,projected)
    compiled=compile_replacements(compiler,source,configuration_inventory.index_files(directory),platform)
    replacements=compiled[2] if compiled is not None else {}
    patterns={}
    if declarations:
        context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'adopted-member-types')
        patterns=compiler_type_context.compile_patterns(compiler,context,lambda:inventory,declarations,platform,
                                                        label='Adopted inline field type')
    image=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,image) as records:
        for oid,(kind,scopes,changes) in edits.items():
            before=replacements[oid] if oid in replacements else records[oid]
            replacements[oid]=extension_member_types.install(before,kind,platform,scopes,changes,patterns,oid)
    return replacements


def scoped_adopted_register(before,after,row,old_inventory,new_inventory):
    """Keep retained stored children out of the temporary inherited field compilation."""
    kind=row['kind']
    if kind not in extension_properties.REGISTER_FIELD_OWNERS or extension_lifecycle.is_own(row):
        return None
    q=configuration_inventory.Q
    fields={q+name for name in extension_properties.REGISTER_FIELDS}
    identity={q+name for name in ('Name','Comment','Synonym','ObjectBelonging','ExtendedConfigurationObject')}
    prior=extension_properties.declaration(before,row['id'],kind,row['name'])[2]
    root,_,owner=extension_properties.declaration(after,row['id'],kind,row['name'])
    stored={q+rule['xml_name'] for rule in metadata_structure.profile(kind)['collections']
            if rule['storage']=='stored_name'}
    old_children,children=(node.findall(q+'ChildObjects/*') for node in (prior,owner))
    old_stored,kept=([child for child in entries if child.tag in stored] for entries in (old_children,children))
    if any(child.attrib or len(child) or not child.text for child in (*old_stored,*kept)):
        return None
    before_names,after_names=(tuple((child.tag,child.text) for child in entries) for entries in (old_stored,kept))
    if before_names!=after_names or len(set(after_names))!=len(after_names):
        return None
    for collection in {child.tag.removeprefix(q) for child in kept}:
        before_ids=extension_lifecycle.collection_order(old_inventory,row['id'],collection)
        after_ids=extension_lifecycle.collection_order(new_inventory,row['id'],collection)
        if before_ids!=after_ids:
            return None
    inline=[child for child in children if child.tag not in stored]
    if (any(child.tag not in fields or child.findtext(q+'Properties/'+q+'ObjectBelonging')!='Adopted'
            or child.findall(q+'InternalInfo/'+extension_properties.XR+'PropertyState') for child in inline)
            or any(prop.tag not in identity for node in (owner,*inline) for prop in node.findall(q+'Properties/*'))):
        return None
    return extension_properties.omit_child_objects(after,root,owner.find(q+'ChildObjects'),set(kept))


def compile_replacements(compiler,source,target,platform):
    if not any(input_path(path) and not configuration_inventory.file_equal(path,source,target) for path in source.keys()|target.keys()):
        return None
    _,_,old,_=configuration_inventory.inventory(source.base,file_backed=True,files=source)
    _,_,new,root=configuration_inventory.inventory(target.base,file_backed=True,files=target)
    edits=list(replacement_edits(source,target,old,new,root['id'],platform))
    if not edits:
        return None
    keys={key for key,_,_ in edits}
    new_files={path for _,_,paths in edits for path in paths}
    owners=[new[oid] for oid in sorted({key.partition('.')[0] for key in keys})]
    replacements=compile_adopted_member_types(compiler,source,target,owners,new,platform)
    if replacements:
        return stage_replacements(compiler.work,source,target,edits,replacements,
                                  directory='without-adopted-member-type-edits')
    replacements=compile_adopted_types(compiler,target,new,owners,platform)
    if replacements:
        return stage_replacements(compiler.work,source,target,edits,replacements)
    languages=[row for row in new.values() if row['kind']=='Language' and row['parent_id']==root['id']]
    scope=compiler.work/'scoped-record-sources'
    scope.mkdir()
    scoped_registers={}
    for row in owners:
        if row['kind'] in extension_properties.REGISTER_FIELD_OWNERS:
            path=row['path']
            projected=scoped_adopted_register(source[path],target[path],row,old,new)
            if projected is not None:
                scoped_registers[path]=projected
    projected_files={}
    if any(row['kind'] in (DECLARATION_OWNERS-{'Enum'})|{'Subsystem'} and row['path'] not in scoped_registers
           or row['kind']=='Enum'
           and extension_lifecycle.collection_order(new,row['id'],'Form') for row in owners):
        scoped_files=set(target)-{'Configuration.xml'}
        stage_whole_export(scope,source,target)
    else:
        config=scoped_configuration(target['Configuration.xml'],root,owners+languages)
        (scope/'Configuration.xml').write_bytes(config)
        scoped_files=new_files|{row['path'] for row in owners+languages}
        write_files(scope,target,scoped_files)
        projected_files.update({path:raw for path,raw in scoped_registers.items() if raw!=target[path]})
    isolated=compiler.work/'scoped-records.cfe'
    expected=target
    adopted={row['id']:row for row in owners if row['kind'] in extension_properties.ADOPTED_INLINE_DATA_COLLECTIONS
             and not extension_lifecycle.is_own(row)}
    subsystems={row['id']:row for row in owners if row['kind']=='Subsystem'}
    pictures={}
    flowcharts=object_resources.routes({row['id']:row for row in owners},codecs={'Flowchart'})
    if keys & flowcharts.keys():
        from crs_tools.changes import graphical_picture_references

        providers={'CommonPicture.'+row['name']:oid for oid,row in new.items() if row['kind']=='CommonPicture'}
        for key in sorted(keys & flowcharts.keys()):
            path=flowcharts[key]['path']
            projected,proof=graphical_picture_references.project_xml(target[path],providers)
            if proof:
                projected_files[path]=projected
                pictures[key]=proof
    for oid,row in adopted.items():
        path=row['path']
        projected=extension_properties.project_adopted_inline_data(
            source[path],target[path],oid,row['kind'],row['name'],platform)
        if projected!=target[path]:
            projected_files[path]=projected
    if projected_files:
        write_files(scope,projected_files,projected_files)
        expected=configuration_inventory.index_files(scope)
    replacements={}
    try:
        compiler.bootstrap_extension(scope,isolated,platform)
    except CompilationRejected:
        replacements=recover_chart_tables(compiler,source,target,owners,new,platform)
        replacements.update(recover_adopted_exchange_data(compiler,source,target,owners,new,platform))
        if not replacements:
            raise
        if keys-replacements.keys():
            write_files(scope,source,{new[oid]['path'] for oid in replacements})
            expected=configuration_inventory.index_files(scope)
            try:
                compiler.bootstrap_extension(scope,isolated,platform)
            except CompilationRejected:
                # The preserved account chart can still require the native CFE base.
                return stage_replacements(compiler.work,source,target,edits,replacements)
    remaining=keys-replacements.keys()
    if remaining:
        exported=compiler.work/'scoped-record-export'
        compiler.export_extension(isolated,exported,platform)
        actual=configuration_inventory.index_files(exported,exclude={'Configuration.xml','ConfigDumpInfo.xml'})
        if actual.keys()!=scoped_files or any(not configuration_inventory.file_equal(name,expected,actual) for name in actual):
            raise ValueError('Isolated CFE records differ from their whole target files')
        image=extension_image.read(isolated)
        with extension_image.open_records(isolated,image) as records:
            replacements.update((key,records[key]) for key in remaining)
        for key,proof in pictures.items():
            replacements[key]=graphical_picture_references.restore_native(replacements[key],proof)
        if remaining & (adopted.keys()|subsystems.keys()):
            baseline=extension_image.read(compiler.base)
            with extension_image.open_records(compiler.base,baseline) as records:
                for key in remaining & adopted.keys():
                    row=adopted[key]
                    path=row['path']
                    compiled=replacements[key]
                    body=extension_properties.install_adopted_inline_data(
                        records[key],compiled,source[path],target[path],key,row['kind'],row['name'],platform,
                        compiled_xml=expected[path])
                    replacements[key]=extension_properties.transfer_common_properties(
                        body,compiled,source[path],target[path],key,row['kind'],row['name'])
                for key in remaining & subsystems.keys():
                    row=subsystems[key]
                    path=row['path']
                    body=extension_property_states.transfer_subsystem_content(records[key],replacements[key],key)
                    replacements[key]=extension_properties.transfer_common_properties(
                        body,replacements[key],source[path],target[path],key,row['kind'],row['name'])
    return stage_replacements(compiler.work,source,target,edits,replacements)
