"""Verify stored-object registration changes in compiled extension CFE."""
from dataclasses import dataclass
from pathlib import PurePosixPath

import compiled_creation
import compiled_dependencies
import compiled_graph
import configuration_export
import extension_adopted_type
import extension_assignments
import extension_body_relations
import extension_image
import extension_member_types
import extension_property_states
import extension_properties
import extension_resource_relations
import extension_task_addressing
import external_data
import external_dependencies
from external_native_donor import CREATION_OWNERS, EDITABLE_KINDS
import command_name_projection
import extension_form_relations
import metadata_context
import metadata_references
import metadata_structure
import module_commit
import native_collections
import native_commands
import native_form_reader
import native_form_roles
import native_metadata as native
import native_object_profiles
import native_object_reader
import native_references
import native_resource_references
import native_streams
import object_resources


ACCOUNTING_KINDS = {'ChartOfAccounts','ChartOfCharacteristicTypes','AccountingRegister','CalculationRegister'}
STANDARD_FORM_OWNERS = {'DocumentJournal','Enum','FilterCriterion','SettingsStorage'}
FORM_OWNERS = {'AccumulationRegister','BusinessProcess','Catalog','ChartOfCalculationTypes',
               'DataProcessor','Document','ExchangePlan','InformationRegister','Report','Task'} | ACCOUNTING_KINDS | STANDARD_FORM_OWNERS
COMMAND_KINDS = {'CommonCommand','CommandGroup'}
SERVICE_KINDS = {'HTTPService','IntegrationService','WebService','WSReference','XDTOPackage'}
TYPE_AND_OPTION_KINDS = extension_body_relations.TYPE_KINDS | extension_body_relations.OPTION_KINDS
STORED_ROOT_KINDS = ({'CommonModule','CommonForm','CommonTemplate','CommonPicture','Role','Sequence','Style','StyleItem','Subsystem',
                      'ExternalDataSource'}
                     | FORM_OWNERS | COMMAND_KINDS | SERVICE_KINDS | TYPE_AND_OPTION_KINDS
                     | extension_body_relations.HANDLER_FIELDS.keys() | extension_assignments.TARGET_KINDS
                     | extension_image.ROOT_COLLECTION_FEATURES.keys())
FORMS = {'CommonForm','Form'}
TEMPLATES = extension_property_states.TEMPLATE_OWNERS
ADOPTABLE_ROOT_KINDS = (extension_property_states.OWNER_ROUTES.keys()|extension_adopted_type.TYPE_OWNERS
                        |{'CommonForm','CommonTemplate','ExternalDataSource','IntegrationService','Language','Role',
                          'Subsystem','Task','XDTOPackage'})
COMPOUND_RESOURCE_CODECS = {'Catalog':'Predefined','ChartOfCharacteristicTypes':'Predefined','ChartOfAccounts':'Predefined',
                            'ChartOfCalculationTypes':'Predefined',
                            'CommonPicture':'Picture','WSReference':'WSDefinition','BusinessProcess':'Flowchart'}
STORED_CHILD_KINDS = {'Form','Subsystem','Template','Recalculation'}
ADOPTED_OWNER_CHILD_KINDS = {'Form','Subsystem','Template'}
ADOPTABLE_CHILD_KINDS = {'Form','Template'}


@dataclass(frozen=True)
class CollectionEdit:
    kind: str
    classes: dict
    before: dict
    after: dict
    roles: dict
    adopted_target: str = None

    def retain_owner_body(self, source, compiled, oid, platform):
        registration=native_object_reader.extension_registration_target
        identities=(compiled_graph.common_identity(native.Parser(raw.decode('utf-8-sig')).documents(),oid)
                    for raw in (source,compiled))
        if any(registration(common)!=self.adopted_target for common in identities):
            raise ValueError('Native extension owner binding differs from the verified adoption: '+oid)
        _,prior,_=native_collections.groups(source,oid,self.kind,platform)
        if any(prior.get(cls)!=members for cls,members in self.before.items()):
            raise ValueError('Native extension owner collections differ from the verified source: '+oid)
        owners={child:cls for cls,members in prior.items() for child in members}
        if self.kind=='Subsystem':
            original,_,previous,_,expected=extension_property_states.subsystem_collection_state(source,compiled,oid)
            if previous!=expected:
                source=extension_property_states.write_states(*original[:2],{
                    extension_property_states.SUBSYSTEM_COLLECTION_STATE: expected})
        body,_=native_collections.edit_collections(source,compiled,oid,self.kind,platform,owners,self.after,{},
                                                  keep_source_body=True,reviewing=False)
        if self.kind=='Subsystem':
            body=extension_property_states.transfer_subsystem_content(body,compiled,oid)
        if self.roles and self.kind in EDITABLE_KINDS:
            documents=native.Parser(compiled.decode('utf-8-sig')).documents()
            expected={role:after for role,(_,after) in self.roles.items()}
            if read_form_roles(oid,self.kind,documents,self.roles,platform)!=expected:
                raise ValueError('Compiled external form assignments differ from the verified target: '+oid)
            body=native_form_roles.rebind_default_forms(body,self.kind,oid,self.roles)
        return body,source

    def apply(self, old, target, metadata):
        if not self.classes:
            return {}
        before,after=(native_object_reader.stored_collections(
            native.Parser(raw.decode('utf-8-sig')).documents(),self.kind) for raw in (old,target))
        for kind,cls in self.classes.items():
            if before.get(cls,[])!=self.before[cls] or after.get(cls,[])!=self.after[cls]:
                raise ValueError('Native extension '+kind+' registration differs from the verified XML')
        metadata[12]=metadata_context.reconcile_children(metadata,before,after,allow_missing=True)
        if self.kind!='Configuration':
            old_children={oid for values in self.before.values() for oid in values}
            new_children={oid for values in self.after.values() for oid in values}
            relations=native.metadata_relations(metadata[14])
            for oid in old_children-new_children:
                relations.pop(oid,None)
            relations.update(dict.fromkeys(sorted(new_children-old_children),1))
            metadata[14]=relation_row(relations)
        return metadata_context.child_group_proof(metadata,after)


@dataclass(frozen=True)
class Lifecycle:
    root: str
    objects: dict
    target: dict
    created: set
    removed: set
    new_streams: dict
    records: set
    collections: dict
    positions: dict
    requested_language_positions: dict
    other_identities: set
    adopted: dict
    form_xml: dict
    resource_xml: dict
    removed_identities: set
    inline_edits: dict
    retired_inline_types: set
    retired_enum_values: set

    def creations(self, ids, packed, root_body, platform, candidate, image, *, renames=None, projected=None):
        if ids:
            request=dict(platform=platform,renames=renames)
            available=dict(self.objects if projected is None else projected)
            with extension_image.open_records(candidate,image) as records:
                for oid in ids:
                    content=self.create(oid,packed,root_body,request,records,available)
                    available[oid]=content.docs
                    yield oid,content

    def create(self, oid, packed, root_body, request, records, available):
        record=self.target[oid]
        kind=record['kind']
        parent=record['parent_id']
        body = native.inflate(packed[oid])
        docs = native.Parser(body.decode('utf-8-sig')).documents()
        streams = {key:packed[key] for key in self.new_streams[oid]}
        declared_commands=extension_properties.declared_commands(record['node'])
        if declared_commands:
            runtime=native_commands.owner_profiles().get(kind)
            if runtime is None:
                raise ValueError('Missing verified native command profile for new extension owner: '+oid)
            layout=native_object_profiles.layout(runtime,request['platform'])
            if list(native_commands.owner_names(docs,oid,record['name'],kind,request['platform']).items())!=declared_commands:
                raise ValueError('New extension command names and identities differ from their whole declaration: '+oid)
            slots=set(native_commands.streams(docs[0],layout).values())
            for key,raw in streams.items():
                if key.partition('.')[0]==oid:
                    continue
                if key not in slots or not module_commit.default_module_companions(module_commit.module_companions(native.inflate(raw))):
                    raise ValueError('Unsupported native module of new extension command: '+key)
        resource=self.resource_xml.get(oid)
        if kind in TEMPLATES:
            template_type=verify_template_body(kind,body)
            has_stream=oid+'.0' in streams
            extension_property_states.verify_template_override(record,body,has_stream,request['platform'])
            if (has_stream and template_type in extension_resource_relations.STRUCTURED_TEMPLATES)!=(resource is not None):
                raise ValueError('New extension template type differs from its verified declaration: '+oid)
        parent_body=root_body if parent==self.root else records[parent]
        image = {parent:parent_body, oid:body, **{key:native.inflate(raw) for key,raw in streams.items()}}
        groups=native_object_reader.stored_collections(docs,kind)
        children={child for group in groups.values() for child in group}
        own=set(compiled_graph.features(record))|compiled_graph.generated(record)
        other=self.other_identities-{self.root,parent,oid}-children-own
        bindings=self.adopted.get(oid,{})
        typed_members=({key for _,key in extension_member_types.explicit_types(record['node'])}
                       if bindings and kind in extension_member_types.OWNERS else set())
        for identity,external in bindings.items():
            common=compiled_graph.common_identity(docs,identity)
            typed=identity in typed_members or kind in extension_adopted_type.TYPE_OWNERS and identity==oid
            target=(extension_adopted_type.registration(common).binding if typed
                    else native_object_reader.extension_registration_target(common))
            if ([native.render(value) for value in (common[0],*common[1][:2])]!=['3','1','0']
                    or target!=external):
                raise ValueError('New extension '+kind+' has an invalid native adoption binding: '+identity)
        if kind=='Role' and bindings:
            extension_resource_relations.adopted_role_target(record,body)
            if (resource is not None)!=(oid+'.0' in streams):
                raise ValueError('Adopted role rights file and native stream differ: '+oid)
        other.difference_update(bindings.values())
        links=compiled_graph.atoms(docs) & other
        if kind=='BusinessProcess':
            extension_assignments.verify(record,self.target,body,request['platform'])
        elif kind=='Task' and oid in self.adopted:
            extension_property_states.verify_assignments(record,self.target,body)
        if links and kind not in FORM_OWNERS|COMMAND_KINDS|extension_body_relations.BODY_RELATION_KINDS|{'Recalculation','WebService'} and resource is None:
            raise ValueError('New extension '+kind+' has unresolved repository dependencies: '+oid)
        change = dict(kind=configuration_export.runtime_kind(record,self.target),object_id=oid,_record=record)
        if kind in FORMS and bindings:
            local_xml,local_layout,_=extension_form_relations.adopted_form(
                record,body,native_form_reader.adopted_layout(image[oid+'.0']),self.form_xml[oid])
            change.update(form_xml=local_xml,_form_layout=local_layout)
        content=compiled_creation.allocate(request,change,available,image,
                                           self.objects[self.root],self.target,packed_streams=streams)
        if children and kind in FORM_OWNERS|EDITABLE_KINDS:
            if oid in self.adopted and kind in extension_property_states.FORM_OWNER_ADOPTION_KINDS:
                extension_property_states.verify_assignments(record,self.target,body)
            else:
                declared=owner_form_roles(record,self.target)
                actual=read_form_roles(oid,kind,docs,declared,request['platform'])
                if actual!=declared:
                    raise ValueError('New extension form assignment differs from its verified XML: '+oid)
        if children:
            content.docs[0][12]=metadata_context.children_row(groups)
            content.docs[0][14]=relation_row(dict.fromkeys([parent,*sorted(children)],1))
        if (links or resource is not None or kind in extension_body_relations.BODY_RELATION_KINDS|ACCOUNTING_KINDS
                or kind=='Task' and oid in self.adopted):
            if '_compiled_types' not in request:
                request.update(extension_form_relations.context(request['platform'],self.target,records,self.objects,self.root,
                                                               renames=request.get('renames')))
            index=request['_compiled_types']
            if resource is not None:
                route=extension_resource_relations.resource_route(kind)
                extension_resource_relations.verify(index,record,body,image[oid+route['suffix']],resource,creating=True)
            change['object_xml']=configuration_export.object_xml(record)
            if kind in extension_body_relations.BODY_RELATION_KINDS or extension_adopted_type.matches(record):
                extension_body_relations.verify_fields(index,record,body,change['object_xml'].encode('utf-8'),
                                                       allow_inherited=oid in self.adopted)
            if kind=='Task' and oid in self.adopted:
                extension_task_addressing.verify(record,index,body)
            compiled_creation.finalize(request,change,content)
            relations=native.metadata_relations(content.docs[0][14])
            if self.unresolved_relations(index,relations) or any(
                    compiled_dependencies.identity_owner(index,key) not in relations for key in links):
                raise ValueError('New extension '+kind+' has unresolved repository dependencies: '+oid)
        if kind in FORMS:
            local_layout=change.get('_form_layout',image[oid+'.0'])
            links=external_dependencies.form_ids(local_layout) & other
            if links or parent!=self.root or bindings:
                change.setdefault('form_xml',self.form_xml[oid])
                self.bind_form_relations(change,content,request,records,available,links)
        return content

    def bind_form_relations(self, change, content, request, records, available, links):
        if '_compiled_types' not in request:
            request.update(extension_form_relations.context(request['platform'],self.target,records,self.objects,self.root,
                                                           renames=request.get('renames')))
        parent=native.val(content.docs[0][3])
        if parent!=self.root:
            request['_native_references'].register(parent,records[parent],native_references.feature_ids(available[parent][0]))
        oid=change['object_id']
        layout=change.get('_form_layout',records[oid+'.0'])
        extension_form_relations.named_value_bindings(change['form_xml'],layout,request)
        selectors={}
        if '_form_layout' not in change:
            path=self.target[oid]['path'][:-4]+'/Ext/Form.xml'
            selectors=command_name_projection.selector_dependencies(request,path,change['form_xml'],layout)
        compiled_creation.finalize(request,change,content,weak_owners=set(selectors.values())-{oid})
        relations=native.metadata_relations(content.docs[0][14])
        values=metadata_references.resolve(change['form_xml'],request)
        references={value for resolved in values.values()
                    for value in (resolved if isinstance(resolved,tuple) else (resolved,))}
        if self.unresolved_relations(request['_compiled_types'],relations) or links-(references|relations.keys()|selectors.keys()):
            raise ValueError('New extension form has unresolved repository dependencies: '+change['object_id'])

    def unresolved_relations(self,index,relations):
        unknown=relations.keys()-self.target.keys()
        return unknown-set(index.facts(self.root).features) if unknown else set()

    def verify_final_relations(self, kept):
        if self.removed_identities:
            for oid,docs in kept.items():
                if self.removed_identities & native.metadata_relations(docs[0][14]).keys():
                    raise ValueError('Final extension has incoming deletion references from '+oid)

    def verify_inline_references(self, candidate, image):
        enum_values=self.retired_enum_values
        data_fields=set(self.retired_inline_types)
        for before,after in self.inline_edits.values():
            data_fields.update(set(before)-set(after)-enum_values)
        if not (enum_values or data_fields):
            return
        codecs=native_streams.STRUCTURED_CODECS if data_fields else {'ManagedForm','Flowchart','Template'}
        routes=object_resources.routes(self.target,codecs=codecs)
        owners=native_streams.asset_owners(self.target) if data_fields else {}
        markers={value.encode('ascii') for value in enum_values|data_fields}
        with extension_image.open_records(candidate,image) as records:
            for key in sorted(self.target.keys()|(routes.keys() & records.keys())):
                route=routes.get(key)
                template_code=None
                if route is not None and route['codec']=='Template':
                    owner=self.target[route['owner_id']]
                    template_code=native_streams.template_content_code(owner['kind'],records[owner['id']])
                    if template_code not in ({'6','7','8'} if data_fields else {'8'}):
                        continue
                raw=records[key]
                if not any(match[0].lower() in markers for match in compiled_dependencies.UUID_BYTES.finditer(raw)):
                    continue
                documents=native.Parser(raw.decode('utf-8-sig')).documents() if route is None else None
                if enum_values:
                    pairs=()
                    if documents is not None:
                        pairs=metadata_references.native_value_pairs(documents)
                    elif template_code=='8':
                        _,pairs=native_resource_references.graphical_template_links(raw)
                    elif route['codec'] in ('ManagedForm','Flowchart'):
                        pairs=metadata_references.resource_value_pairs(route['codec'],raw)
                    found={value for _,value in pairs}&enum_values
                    if found:
                        raise ValueError('Final extension references retired Enum values in '+key+': '+','.join(sorted(found)))
                if data_fields:
                    if documents is not None:
                        references=compiled_graph.atoms(documents)
                    else:
                        owner=self.target[route['owner_id']]
                        body=records[owner['id']] if template_code is not None else b''
                        references=external_dependencies.stream_references(owner['kind'],owner['id'],body,
                            {key:raw},owners,partial=True)
                    found=references&data_fields
                    if found:
                        raise ValueError('Final extension references retired data fields in '+key+': '+','.join(sorted(found)))


def relation_row(relations):
    a=native.atom
    return [a(len(relations)),*map(a,relations),*map(a,relations.values())]


def owner_form_roles(record, inventory):
    kind=record['kind']
    prefix=kind+'.'+record['name']+'.Form.'
    names={row['name']:oid for oid,row in inventory.items()
           if row['parent_id']==record['id'] and row['kind']=='Form'}
    selectors=None
    if kind in EDITABLE_KINDS:
        from external_form_creation import default_form_names

        selectors=default_form_names(record['path'],configuration_export.object_xml(record))
    q=configuration_export.Q
    declared={}
    runtime_kind=metadata_structure.profile(kind)['runtime_name']
    for role in native_form_roles.profiles()[runtime_kind]['properties']:
        name=record['node'].findtext(q+'Properties/'+q+role,'')
        if name:
            if selectors is not None:
                local=selectors.get(role)
            else:
                local=name.removeprefix(prefix) if name.startswith(prefix) else None
            if local not in names:
                raise ValueError('Extension form assignment is outside its owner collection: '+name)
            declared[role]=names[local]
    return declared


def read_form_roles(oid, kind, body, roles, platform):
    try:
        runtime_kind=metadata_structure.profile(kind)['runtime_name']
        return native_object_reader.assignment_references(body,oid,runtime_kind,roles,platform)
    except (IndexError,TypeError):
        raise ValueError('Unsupported native form assignment layout: '+oid) from None


def collection_order(records,parent,kind):
    q=configuration_export.Q
    nodes=records[parent]['node'].findall(q+'ChildObjects/'+q+kind)
    if not nodes:
        return []
    names={row['name']:oid for oid,row in records.items()
           if row['parent_id']==parent and row['kind']==kind}
    return [names[node.text] for node in nodes]


def stored_permutations(source,target,parent,*,kinds=None):
    profile=metadata_structure.profile(source[parent]['kind'])
    classes={row['xml_name']:row['item_class_id'] for row in profile['collections']
             if row['storage']=='stored_name' and row.get('item_class_id')
             and (kinds is None or row['xml_name'] in kinds)}
    if not classes:
        return {}
    orders=[]
    q=configuration_export.Q
    for records in (source,target):
        children=[node for node in records[parent]['node'].findall(q+'ChildObjects/*')
                  if node.tag.removeprefix(q) in classes]
        if not children:
            return {}
        names={(row['kind'],row['name']):oid for oid,row in records.items()
               if row['parent_id']==parent and row['kind'] in classes}
        groups={}
        for node in children:
            kind=node.tag.removeprefix(q)
            groups.setdefault(kind,[]).append(names[kind,node.text])
        orders.append(groups)
    before,after=orders
    result={}
    for kind in sorted(before.keys() & after.keys()):
        slots=metadata_context.permutation_slots(before[kind],after[kind])
        if slots:
            result[kind]=classes[kind],{after[kind][slot] for slot in slots}
    return result


def child_permutations(source, target, changed, root):
    result={}
    for parent in changed & source.keys() & target.keys():
        old,new=source[parent],target[parent]
        if old['parent_id']!=root or new['parent_id']!=root or old['kind']!=new['kind']:
            continue
        orders=stored_permutations(source,target,parent,kinds=ADOPTED_OWNER_CHILD_KINDS)
        if not orders:
            continue
        for _,moved in orders.values():
            if any(not is_own(source[oid]) or not is_own(target[oid])
                   or not allows_stored_child(target[oid],target,source,root,False) for oid in moved):
                raise ValueError('Cannot reorder an extension child without stable ownership: '+parent)
        result[parent]={kind:cls for kind,(cls,_) in orders.items()}
    return result


def direct_stream_route(kind,route):
    return (route['codec'] in ('Module','Rights')
            or (kind,route['role']) in {('XDTOPackage','Package'),('ScheduledJob','Schedule'),('Style','Style')}
            or (kind in ('Subsystem','CommonCommand') and route['codec']=='CommandInterface'))


def compound_stream_route(kind,route):
    codec=route['codec']
    return codec=='Help' or COMPOUND_RESOURCE_CODECS.get(kind)==codec


def record_paths(key,record,files,*,verified_resources):
    _,separator,suffix=key.partition('.')
    if not separator:
        return [record['path']]
    route=native_streams.routes(record['kind']).get('.'+suffix)
    if route and direct_stream_route(record['kind'],route):
        return [native_streams.export_path(record,route)]
    if record['kind'] in FORMS and route and route['codec']=='ManagedForm':
        stem=str(PurePosixPath(record['path']).with_suffix(''))
        module=stem+native_streams.FORM_MODULE_SUFFIX
        layout=native_streams.export_path(record,route)
        return sorted([layout,module] if module in files else [layout])
    if record['kind'] in TEMPLATES and route and route['codec']=='Template':
        template=object_resources.routes({record['id']:record},codecs={'Template'}).get(key)
        if template is not None and template['template_type'] in extension_resource_relations.TEMPLATE_TYPES:
            return sorted(path for path in files if object_resources.matches(template,path))
    if route and compound_stream_route(record['kind'],route):
        codec=route['codec']
        if codec in ('Help','Predefined','Flowchart') and verified_resources.get(key)!=codec:
            raise ValueError(f'Extension lifecycle {codec} stream has no verified bundle: '+key)
        resource=object_resources.routes({record['id']:record},codecs={route['codec']})[key]
        return sorted(path for path in files if object_resources.matches(resource,path))
    raise ValueError('Unsupported extension lifecycle stream: '+key)


def command_module_path(key,asset):
    if asset is None or asset['kind']!='Command' or not asset['path']:
        return None
    route=native_streams.routes('Command').get('.'+key.partition('.')[2])
    return native_streams.export_path(asset,route) if route is not None and route['codec']=='Module' else None


def verify_template_body(kind, body):
    template_type=native_streams.TEMPLATE_TYPES.get(native_streams.template_content_code(kind,body))
    if template_type not in extension_resource_relations.TEMPLATE_TYPES:
        raise ValueError('Unsupported extension template content type: '+str(template_type))
    return template_type


def is_own(record):
    q=configuration_export.Q
    return record['node'].findtext(q+'Properties/'+q+'ObjectBelonging') in (None,'Own')


def adoption_bindings(record):
    """Read declared base UUIDs for a root object and its embedded adoptions."""
    q=configuration_export.Q
    bindings={}
    for node in record['node'].iter():
        if 'uuid' not in node.attrib:
            continue
        props=node.find(q+'Properties')
        if props is None or props.findtext(q+'ObjectBelonging')!='Adopted':
            continue
        declared=props.findall(q+'ExtendedConfigurationObject')
        identity=compiled_graph.identifier(node.get('uuid'))
        if len(declared)!=1 or len(declared[0]) or declared[0].attrib or not declared[0].text:
            raise ValueError('New extension object requires an own declaration or a verified adoption: '+identity)
        bindings[identity]=compiled_graph.identifier(declared[0].text)
    if record['id'] not in bindings:
        raise ValueError('New extension object requires an own declaration or a verified adoption: '+record['id'])
    return bindings


def is_own_child_owner(inventory, oid, root, kind):
    row=inventory.get(oid)
    return row is not None and is_own(row) and supports_child_registration(row,root,kind)


def supports_child_registration(row, root, kind):
    if kind=='Form':
        return row['kind'] in EDITABLE_KINDS or (row['kind'] in FORM_OWNERS and row['parent_id']==root)
    if kind=='Subsystem':
        return row['kind']=='Subsystem'
    if kind in EDITABLE_KINDS:
        return row['kind']==CREATION_OWNERS[kind]
    return kind in STORED_CHILD_KINDS and any(rule['storage']=='stored_name' and rule['item_type']==kind
                                    for rule in metadata_structure.profile(row['kind'])['collections'])


def allows_stored_child(row, current, other, root, other_absent):
    parent=row['parent_id']
    kind=row['kind']
    if parent==root:
        return kind in STORED_ROOT_KINDS
    if is_own_child_owner(current,parent,root,kind):
        return (kind not in ADOPTABLE_CHILD_KINDS or is_own(row)) and (
            other_absent or is_own_child_owner(other,parent,root,kind))
    if kind not in ADOPTED_OWNER_CHILD_KINDS or (kind not in ADOPTABLE_CHILD_KINDS and not is_own(row)):
        return False
    scope=adopted_owner_scope(current,parent,root,kind)
    return bool(scope and (len(scope)==1 or is_own(row)) and (
        other_absent or scope==adopted_owner_scope(other,parent,root,kind)))


def adopted_owner_scope(inventory,oid,root,child_kind):
    """Verify the adopted owner and, for an external table, its provider."""
    row=inventory.get(oid)
    if row is None or is_own(row) or not supports_child_registration(row,root,child_kind):
        return ()
    identity=(oid,row['kind'],adoption_bindings(row)[oid])
    if row['parent_id']==root and row['kind'] in ADOPTABLE_ROOT_KINDS:
        return (identity,)
    if child_kind=='Form' and row['kind']=='Table':
        provider=adopted_owner_scope(inventory,row['parent_id'],root,row['kind'])
        if provider:
            return (*provider,identity)
    return ()


def verify_removed_branches(binding, source, objects, removed):
    owners={}
    for oid in removed:
        record=source[oid]
        if record['parent_id'] in removed:
            cls=configuration_export.class_id(record,source)
            owners.setdefault(record['parent_id'],{})[cls]=record['kind']
    for oid,docs,packed,_ in external_data.iter_native(binding.index,owners,stream_filter=lambda *_:False):
        expected={cls:collection_order(source,oid,kind) for cls,kind in owners[oid].items()}
        if any(not children or not set(children)<=removed for children in expected.values()):
            raise ValueError('Extension branch removal requires its complete stored collections: '+oid)
        body=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        groups=native_object_reader.stored_collections(body,source[oid]['kind'])
        child_descriptors=metadata_context.child_groups(docs[0])
        if {key:ids for key,ids in groups.items() if ids}!=expected or (
                child_descriptors and {key:set(ids) for key,ids in child_descriptors.items()}!=
                {cls:set(children) for cls,children in expected.items()}):
            raise ValueError('Removed extension child collection differs from verified source: '+oid)
        for cls,children in expected.items():
            for child in children:
                header=objects[child][0]
                if (native.val(header[2]),native.val(header[3]),native.val(header[9]))!=(cls,oid,source[child]['name']):
                    raise ValueError('Removed extension child descriptor disagrees with XML: '+child)


def subsystem_collection_edits(source, target, changed):
    touched={}
    for parent in changed & source.keys() & target.keys():
        if source[parent]['kind'] not in ('Configuration','Subsystem'):
            continue
        before,after=(collection_order(records,parent,'Subsystem') for records in (source,target))
        if before==after:
            continue
        if source[parent]['kind']=='Subsystem' and not (is_own(source[parent]) and is_own(target[parent])):
            rows=[inventory[parent] for inventory in (source,target)]
            if (any(is_own(row) for row in rows)
                    or adoption_bindings(rows[0])[parent]!=adoption_bindings(rows[1])[parent]):
                raise ValueError('Cannot change a subsystem collection with unstable adoption: '+parent)
        existing=(set(before)|set(after)) & source.keys() & target.keys()
        for oid in existing:
            if source[oid]['parent_id']!=target[oid]['parent_id']:
                raise ValueError('Cannot move an existing subsystem: '+oid)
        retained=set(before)&set(after)
        old_order,new_order=([oid for oid in order if oid in retained] for order in (before,after))
        for old,new in zip(old_order,new_order):
            if old!=new and not (is_own(source[old]) and is_own(target[old])):
                raise ValueError('Cannot reorder an adopted subsystem: '+old)
        touched[parent]={'Subsystem':metadata_structure.profile('Subsystem')['class_id']}
    return touched


def form_assignment_edits(source, target, changed, root):
    edits={}
    for oid in changed & source.keys() & target.keys():
        if not all(is_own_child_owner(inventory,oid,root,'Form') for inventory in (source,target)):
            if target[oid]['kind']!='Table':
                continue
            scopes=tuple(adopted_owner_scope(inventory,oid,root,'Form') for inventory in (source,target))
            if not scopes[0] or scopes[0]!=scopes[1]:
                continue
        old,new=(owner_form_roles(inventory[oid],inventory) for inventory in (source,target))
        roles={name:(old.get(name,native.ZERO),new.get(name,native.ZERO)) for name in sorted(old.keys()|new.keys())
               if old.get(name)!=new.get(name)}
        if roles:
            edits[oid]=roles
    return edits


def collection_edits(source, target, created, removed, changed, objects, touched, form_assignments):
    for selected,inventory in ((created,target),(removed,source)):
        for oid in selected:
            row=inventory[oid]
            parent=row['parent_id']
            if parent in source and parent in target:
                touched.setdefault(parent,{})[row['kind']]=configuration_export.class_id(row,inventory)
    for oid in form_assignments:
        touched.setdefault(oid,{})
    if not touched.keys()<=changed:
        raise ValueError('Extension lifecycle owner has no reviewed native change')
    edits={}
    positions={}
    requested_language_positions={}
    for parent,classes in sorted(touched.items()):
        before={cls:collection_order(source,parent,kind) for kind,cls in classes.items()}
        after={cls:collection_order(target,parent,kind) for kind,cls in classes.items()}
        for kind,cls in classes.items():
            previous={oid:index for index,oid in enumerate(before[cls])}
            for oid in previous:
                header=objects[oid][0]
                if (native.val(header[2]),native.val(header[3]),native.val(header[9]))!=(cls,parent,source[oid]['name']):
                    raise ValueError('Extension '+kind+' descriptor disagrees with XML: '+oid)
            if kind=='Language':
                # The root registration remains authoritative after a requested-only reorder.
                same_members=previous.keys()==set(after[cls])
                requested_language_positions.update({oid:index for index,oid in enumerate(after[cls])
                    if oid in previous and (same_members or previous[oid]!=index
                                            or int(native.val(objects[oid][0][10]))!=index)})
                continue
            for index,oid in enumerate(after[cls]):
                if oid in previous and previous[oid]!=index:
                    if int(native.val(objects[oid][0][10]))!=previous[oid]:
                        raise ValueError('Extension '+kind+' position differs from its native registration: '+oid)
                    positions[oid]=index
        kind=target[parent]['kind']
        adopted_target=None
        if kind!='Configuration' and ADOPTED_OWNER_CHILD_KINDS & classes.keys() and not is_own(target[parent]):
            adopted_target=adoption_bindings(target[parent])[parent]
        edits[parent]=CollectionEdit(kind,classes,before,after,form_assignments.get(parent,{}),adopted_target)
    return edits,positions,requested_language_positions


def prepare(binding, before_files, after_files, delta, bindings, *, verified_resources=None):
    verified_resources=verified_resources or {}
    created={key for key in delta['added'] if '.' not in key}
    removed={key for key in delta['removed'] if '.' not in key}
    changed=set(delta['changed'])
    inline_classes={metadata_structure.profile(kind)['class_id'] for kind in extension_properties.DATA_OWNERS}
    form_classes={metadata_structure.profile(kind)['class_id'] for kind in FORM_OWNERS|EDITABLE_KINDS}
    changed_bodies={key for key in changed if '.' not in key}
    inline_bodies={key for key in changed_bodies if binding.records[key]['class_id'] in inline_classes}
    form_bodies={key for key in changed_bodies if binding.records[key]['class_id'] in form_classes}
    if not (created or removed or inline_bodies or form_bodies or any(any(
            name=='Configuration.xml' or name.startswith('Subsystems/') for name in bindings[key]) for key in changed_bodies)):
        return None
    _,_,source,source_root=configuration_export.inventory(before_files.base,file_backed=True,files=before_files)
    _,_,target,target_root=configuration_export.inventory(after_files.base,file_backed=True,files=after_files)
    root=binding.root_id
    if (source_root['id']!=root or target_root['id']!=root or source.keys()!=binding.index.entries.keys()
            or created!=target.keys()-source.keys() or removed!=source.keys()-target.keys()):
        raise ValueError('Extension object lifecycle differs from the verified XML inventory')
    own_removals = (TEMPLATES | COMMAND_KINDS | SERVICE_KINDS | TYPE_AND_OPTION_KINDS | ACCOUNTING_KINDS
                    | extension_body_relations.HANDLER_FIELDS.keys()
                    | STANDARD_FORM_OWNERS | extension_assignments.TARGET_KINDS
                    | extension_image.ROOT_COLLECTION_FEATURES.keys()
                    | {'CommonPicture','Role','Sequence','Style','StyleItem','Subsystem'})
    for oid in removed:
        row=source[oid]
        parent=row['parent_id']
        kind=row['kind']
        valid=allows_stored_child(row,source,target,root,parent in removed)
        if not valid or (kind in own_removals-ADOPTABLE_ROOT_KINDS-ADOPTABLE_CHILD_KINDS and not is_own(row)):
            raise ValueError('Unsupported stored object removal in the extension: '+oid)
    adopted={}
    for oid in created:
        row=target[oid]
        parent=row['parent_id']
        kind=row['kind']
        valid=allows_stored_child(row,target,source,root,parent in created)
        if not valid:
            raise ValueError('Unsupported stored object creation in the extension: '+oid)
        if not is_own(row):
            if not (kind in ADOPTABLE_ROOT_KINDS and parent==root or kind in ADOPTABLE_CHILD_KINDS and parent!=root):
                raise ValueError('New extension object requires an own declaration or a verified adoption: '+oid)
            adopted[oid]=adoption_bindings(row)

    touched=subsystem_collection_edits(source,target,changed)
    touched.update(child_permutations(source,target,changed_bodies,root))
    if root in changed:
        for kind,(cls,moved) in stored_permutations(source,target,root).items():
            if kind!='Language' and any(not is_own(records[oid]) for records in (source,target) for oid in moved):
                raise ValueError('Cannot reorder an adopted extension '+kind)
            touched.setdefault(root,{})[kind]=cls
    form_assignments=form_assignment_edits(source,target,form_bodies,root)
    inline_edits={}
    retired_enum_values=set()
    for oid in sorted(inline_bodies):
        kind=source[oid]['kind']
        left,right=(records[oid]['node'] for records in (source,target))
        groups=extension_properties.editable_inline_data(kind,left,right)
        if groups:
            if 'EnumValue' in groups:
                prior,final=({oid for oid,_ in metadata_references.enum_values(row['node'])} for row in (source[oid],target[oid]))
                retired_enum_values.update(prior-final)
            groups=extension_properties.data_collections(kind)
            before,after=(extension_properties.inline_features(row['node'],groups) for row in (source[oid],target[oid]))
            if set(before)!=set(after):
                inline_edits[oid]=before,after
    if not (created or removed or touched or inline_edits or form_assignments):
        return None
    objects=binding.documents()
    verify_removed_branches(binding,source,objects,removed)
    collections,positions,requested_language_positions=collection_edits(
        source,target,created,removed,changed,objects,touched,form_assignments)

    removed_identities={key for key,owner in binding.owners.items() if owner in removed}
    removed_identities.update(key for oid in removed for key in compiled_graph.generated(source[oid]))
    removed_identities.update(compiled_graph.identifier(node.get('uuid'))
                              for oid in removed for node in source[oid]['node'].iter() if 'uuid' in node.attrib)
    for before,after in inline_edits.values():
        removed_identities.update(set(before)-set(after))
    retired_inline_types=set()
    new_inline_types=set()
    for oid in inline_edits:
        before,after=(compiled_graph.generated(inventory[oid]) for inventory in (source,target))
        retired_inline_types.update(before-after)
        new_inline_types.update(after-before)
    removed_identities.update(retired_inline_types)
    old_records={key for key,row in binding.records.items() if row['object_id'] in removed}
    if not old_records<=set(delta['removed']):
        raise ValueError('Deleted extension object still has native records')
    created_assets=native_streams.asset_owners({oid:target[oid] for oid in created})
    removed_assets=native_streams.asset_owners({oid:source[oid] for oid in removed})
    new_streams={oid:set() for oid in created}
    for key in delta['added']:
        prefix,separator,_=key.partition('.')
        if separator and prefix in created:
            new_streams[prefix].add(key)
        elif separator and command_module_path(key,created_assets.get(prefix)) is not None:
            new_streams[created_assets[prefix]['object_id']].add(key)
    for oid,streams in new_streams.items():
        kind=target[oid]['kind']
        allowed={oid+slot for slot,route in native_streams.routes(kind).items()
                 if direct_stream_route(kind,route) or (kind in FORMS and route['codec']=='ManagedForm')
                 or (kind in TEMPLATES and route['codec']=='Template')
                 or compound_stream_route(kind,route)}
        if kind in native_commands.owner_profiles():
            allowed.update(key for key in streams if command_module_path(key,created_assets.get(key.partition('.')[0])) is not None)
        requires_primary_stream=(kind in FORMS|{'CommonPicture'}
                                 or kind in TEMPLATES|{'Role','XDTOPackage'} and oid not in adopted)
        if not streams<=allowed or (requires_primary_stream and oid+'.0' not in streams):
            raise ValueError('New extension '+kind+' has an invalid stream set: '+oid)
    new_records=created|{key for streams in new_streams.values() for key in streams}
    for selected,inventory,files,assets in ((old_records,source,before_files,removed_assets),
                                           (new_records,target,after_files,created_assets)):
        for key in selected:
            oid=key.partition('.')[0]
            command_path=command_module_path(key,assets.get(oid))
            if command_path is not None:
                paths=[command_path]
            elif oid in inventory:
                paths=record_paths(key,inventory[oid],files,verified_resources=verified_resources)
            else:
                raise ValueError('Extension lifecycle stream has no verified owner: '+key)
            if bindings.get(key)!=paths:
                raise ValueError('Extension lifecycle record differs from its declared export files: '+key)
    generated={}
    features={}
    borrowed=set()
    for inventory in (source,target):
        for oid,row in inventory.items():
            for key in compiled_graph.generated(row):
                generated.setdefault(key,set()).add(oid)
            for key in compiled_graph.features(row):
                features.setdefault(key,set()).add(oid)
            for node in row['node'].iter():
                if node.tag==configuration_export.Q+'ExtendedConfigurationObject' and node.text:
                    borrowed.add(compiled_graph.identifier(node.text))
    identities=binding.owners.keys()|features.keys()|borrowed
    collision=created & (identities|generated.keys())
    collision.update(key for key,owners in generated.items()
                     if (owners & created or key in new_inline_types) and (len(owners)>1 or key in identities or key in target))
    new_features={key for key,owners in features.items() if owners & created}
    new_features.update(value for before,after in inline_edits.values() for value in set(after)-set(before))
    collision.update(key for key in new_features if (len(features[key])>1 or key in binding.owners
                     or key in generated or key in target or key in borrowed))
    if collision:
        raise ValueError('New extension UUID overlaps a native identity: '+min(collision))
    adoption_targets={target for bindings in adopted.values() for target in bindings.values()}
    if adoption_targets & (binding.owners.keys()|features.keys()|generated.keys()|target.keys()):
        raise ValueError('New extension adoption overlaps a local CFE identity')
    records=old_records|new_records
    form_xml={oid:configuration_export.form_xml(target[oid],after_files)
              for oid in created if target[oid]['kind'] in FORMS}
    resource_xml={oid:after_files[path].decode('utf-8-sig') for oid in created
                  if (path:=extension_resource_relations.export_path(target[oid],after_files)) is not None}
    return Lifecycle(root,objects,target,created,removed,new_streams,records,collections,positions,requested_language_positions,
                     identities|generated.keys()|created,adopted,form_xml,resource_xml,removed_identities,inline_edits,
                     retired_inline_types,retired_enum_values)
