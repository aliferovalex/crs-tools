"""Verify resource and assignment overrides on adopted CFE objects."""
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import compiled_graph
import configuration_export
import extension_assignments
import extension_image
import extension_properties
import extension_task_addressing
import metadata_identifiers
import native_form_roles
import native_metadata as native
import native_object_reader
import native_streams
import xml_compare
import xml_namespaces


Q=configuration_export.Q
XR=extension_properties.XR
STATE_IDS={
    'ObjectModule':'a637f77f-3840-441d-a1c3-699c8c5cb7e0',
    'ManagerModule':'d1b64a2c-8078-4982-8190-8f81aefda192',
    'RecordSetModule':'9f36fd70-4bf4-47f6-b235-935f73aab43f',
    'ValueManagerModule':'3e58c91f-9aaa-4f42-8999-4baf33907b75',
    'CommandModule':'078a6af8-d22c-4248-9c33-7e90075a3d2c',
    'Module':'d5963243-262e-4398-b4d7-fb16d06484f6',
    'Flowchart':'db3ee9cf-18c2-46b9-baed-8774629bae57',
    'Task':'e0084c38-04d3-4089-a4f0-40735edd1528',
    'Addressing':'ecd25ed0-49f3-4efc-accc-aef0ad1da2fe',
    'MainAddressingAttribute':'6ac2b7da-1ae1-4c98-9cc9-45415e84ac92',
    'CurrentPerformer':'d7bee74f-4650-4970-a96a-e11b9adfaa7d',
    'DefaultObjectForm':'b69601f3-4cf6-11d4-9415-008048da11f9',
    'DefaultFolderForm':'b69601f4-4cf6-11d4-9415-008048da11f9',
    'DefaultListForm':'b69601f5-4cf6-11d4-9415-008048da11f9',
    'DefaultChoiceForm':'b69601f6-4cf6-11d4-9415-008048da11f9',
    'DefaultFolderChoiceForm':'2b191b80-4ada-11d6-a3c9-0050bae0a776',
    'AuxiliaryObjectForm':'98388ad1-7b6f-4049-bfdb-02b3e3789cdc',
    'AuxiliaryFolderForm':'53c0f725-cc2e-4a43-a19b-3740401a996b',
    'AuxiliaryListForm':'367b60f5-2ad5-4399-a6b0-3dd8e4ac3650',
    'AuxiliaryChoiceForm':'4f0c02fe-c9da-4f51-ae93-e69119d4eb2c',
    'AuxiliaryFolderChoiceForm':'8c626437-9d8e-44dc-b70d-fc827b097643',
    'DefaultForm':'3e8c558e-64b4-405d-8ad3-7faf63b866ba',
    'AuxiliaryForm':'2b017861-cb7f-449d-812a-3bd6a81b0177',
    'DefaultSettingsForm':'60b51f1c-0ba8-4004-bfe3-430bd20b68a8',
    'AuxiliarySettingsForm':'4f4cf10a-99fa-4139-9a31-731e409d3a9e',
    'DefaultVariantForm':'1021f579-255c-47c6-a880-01bfd163449e',
    'AuxiliaryVariantForm':'1831ac47-f9ec-4720-919a-480f5a5c874d',
    'MainDataCompositionSchema':'43678597-7217-4072-81e0-568f44ff6f3d',
}
OWNER_ROUTES={
    kind:{role:row for row in native_streams.routes(kind).values()
          if row['codec'] in codecs and (role:=PurePosixPath(row['path']).stem) in STATE_IDS}
    for kind,codecs in {
        'Catalog':{'Module'},'CommonModule':{'Module'},'Document':{'Module'},
        'Report':{'Module'},'DataProcessor':{'Module'},'ExchangePlan':{'Module'},
        'HTTPService':{'Module'},'WebService':{'Module'},'BusinessProcess':{'Module','Flowchart'},
        'Task':{'Module'},'InformationRegister':{'Module'},'AccumulationRegister':{'Module'},
        'AccountingRegister':{'Module'},'CalculationRegister':{'Module'},
        'ChartOfAccounts':{'Module'},'ChartOfCalculationTypes':{'Module'},'ChartOfCharacteristicTypes':{'Module'},
        'Enum':{'Module'},'DocumentJournal':{'Module'},'FilterCriterion':{'Module'},'SettingsStorage':{'Module'},
        'Constant':{'Module'},'Sequence':{'Module'},'IntegrationService':{'Module'},'CommonCommand':{'Module'},
    }.items()
}
REFERENCE_TARGETS={
    **{kind:{role:'Form' for role in native_form_roles.profiles()[kind]['properties'] if role in STATE_IDS}
       for kind in ('Catalog','Document','Report','DataProcessor')},
    'BusinessProcess':{'Task':'Task'},
    'Task':{'Addressing':'InformationRegister','MainAddressingAttribute':'AddressingAttribute',
            'CurrentPerformer':'SessionParameter'},
}
REFERENCE_TARGETS['Report']['MainDataCompositionSchema']='Template'
OWNED_REFERENCE_TARGETS={'Form','Template'}
BASE_OBJECT_STATE='9595ddd6-e72c-47ad-a156-672db811628c'
SUBSYSTEM_COLLECTION_STATE='c6690627-40cf-4741-8719-4e7feb832b84'
FORM_OWNER_ADOPTION_KINDS={'Catalog','Document','Report','DataProcessor'}
FORM_OWNER_ADOPTION_STATE='cf4abea3-37b2-11d4-940f-008048da11f9'
BEFORE_BASE_STATES={STATE_IDS['CurrentPerformer'],extension_task_addressing.STATE_ID,
                    SUBSYSTEM_COLLECTION_STATE,FORM_OWNER_ADOPTION_STATE,STATE_IDS['MainDataCompositionSchema']}
OWNER_STATES={kind:{role:STATE_IDS[role] for role in routes} for kind,routes in OWNER_ROUTES.items()}
for kind,references in REFERENCE_TARGETS.items():
    OWNER_STATES.setdefault(kind,{}).update({role:STATE_IDS[role] for role in references})
OWNER_STATES['SettingsStorage']['ManagerModule']='0c8cad23-bf8c-468e-b49e-12f1927c048b'
OWNER_FOLDERS={configuration_export.folder(kind):kind for kind in OWNER_STATES}
# These borrowed declarations omit properties required by ibcmd's full module
# compiler. Their BSL can still be packed without materializing those properties.
INHERITED_MODULE_OWNER_FIELDS={'Constant':'Type','CommonCommand':'Group'}
FAILED_PROPERTY=re.compile(
    r'failed to project ([^/]+/[^/]+\.xml): adopted ([A-Za-z]+) ([0-9a-f-]{36}) '
    r'lists property ([0-9a-f-]{36}), which the extension export does not know'
)


def verify_target(files,projected=()):
    """A resource file alone cannot activate its override in Designer."""
    for path in files:
        kind=OWNER_FOLDERS.get(path.partition('/')[0])
        if kind is None or not path.endswith(('.bsl','/Ext/Flowchart.xml')):
            continue
        parts=PurePosixPath(path).parts
        if len(parts)!=4 or parts[2]!='Ext':
            continue
        role=PurePosixPath(parts[-1]).stem
        route=OWNER_ROUTES.get(kind,{}).get(role)
        if route is None or '/'.join(parts[2:])!=route['path']:
            continue
        declaration=parts[0]+'/'+parts[1]+'.xml'
        if declaration not in files or path in projected:
            continue
        raw=files[declaration]
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            raise ValueError('Unsafe extension XML declaration')
        document=ElementTree.fromstring(raw)
        node=document.find(Q+kind)
        if node is None or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        states=[state.findtext(XR+'State') for state in node.findall(Q+'InternalInfo/'+XR+'PropertyState')
                if state.findtext(XR+'Property')==role]
        if states!=['Extended']:
            raise ValueError('Adopted '+kind+' '+route['codec'].lower()+' requires an Extended property state: '+path)


def rejected_property(key,row):
    match=FAILED_PROPERTY.fullmatch(row.get('message') or '')
    if (match and OWNER_FOLDERS.get(match[1].partition('/')[0])==match[2]
        and match[3]==key and match[4] in OWNER_STATES[match[2]].values()):
        return match[1],match[4]
    return None


def opaque_task(row):
    return (row.get('disposition')=='opaque' and row.get('part_count')==1 and not row.get('outputs')
            and row.get('logical_name')==row.get('logical_key')
            and 'metadata_source.task.unknown.legacy_option_none' in (row.get('message') or ''))


def native_state(raw,key,name=None):
    """Validate the shared native registrations of an adopted object."""
    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    common=compiled_graph.common_identity(docs,key,name)
    target=native_object_reader.extension_registration_target(common)
    if ([native.render(value) for value in (common[0],*common[1][:2])]!=['3','1','0']
            or target in (None,native.ZERO,key)):
        return None
    flags=registration_flags(common)
    if flags is None:
        return None
    return docs,common,target,flags


def registration_flags(common):
    pairs=list(zip(common[7:-2:2],common[8:-2:2]))
    flags={native.val(identity):native.val(flag) for identity,flag in pairs}
    return flags if len(flags)==len(pairs) else None


def update_states(common,overrides):
    pairs=list(zip(common[7:-2:2],common[8:-2:2]))
    updated=[pair for pair in pairs if native.val(pair[0]) not in overrides]
    for identity,value in overrides.items():
        if value is None:
            continue
        pair=(native.atom(identity),native.atom(value))
        if identity in BEFORE_BASE_STATES:
            position,=(index for index,(key,_) in enumerate(updated) if native.val(key)==BASE_OBJECT_STATE)
            updated.insert(position,pair)
        else:
            updated.append(pair)
    common[6:-2]=[native.atom(len(updated)),*(item for pair in updated for item in pair)]


def write_states(docs,common,overrides):
    update_states(common,overrides)
    return native.text_bytes(docs)


def subsystem_collection_state(source,target,key,*,compiled=False):
    """Keep the extension marker once the native collections were activated."""
    original=native_state(source,key) if source is not None else None
    candidate=native_state(target,key)
    if candidate is None or (source is not None and (original is None or original[2]!=candidate[2])):
        raise ValueError('Subsystem collection changed the adoption binding: '+key)
    previous=original[3].get(SUBSYSTEM_COLLECTION_STATE) if original is not None else None
    observed=candidate[3].get(SUBSYSTEM_COLLECTION_STATE)
    expected=previous
    if original is not None:
        cls=metadata_identifiers.class_id('Subsystem')
        before,after=(native_object_reader.stored_collections(state[0],'Subsystem',{cls}).get(cls,[])
                      for state in (original,candidate))
        old_content,new_content=(tuple(oid for oid,_ in native_object_reader.subsystem_content_atoms(state[0]))
                                 for state in (original,candidate))
        if before!=after or old_content!=new_content:
            expected='3'
    elif native_object_reader.subsystem_content_atoms(candidate[0]) or not compiled and observed=='3':
        expected='3'
    # The compiler can emit CheckValue. Designer adds Extended when the
    # child registration or content of an adopted owner changes and retains it when empty.
    if (previous not in (None,'3')
            or observed!=expected and (not compiled or observed not in (None,'2'))):
        raise ValueError('Subsystem collection state differs from its native registration: '+key)
    return original,candidate,previous,observed,expected


def set_new_subsystem_defaults(documents,declaration,platform):
    """Restore the native defaults omitted from a newly adopted declaration."""
    import native_object_profiles

    layout=native_object_profiles.layout('Subsystem',platform)
    declared=declaration.find(Q+'Properties')
    states={item.findtext(XR+'Property') for item in declaration.findall(Q+'InternalInfo/'+XR+'PropertyState')}
    changed=False
    for field in layout.get('adopted_default_properties',()):
        if declared.find(Q+field) is not None or field in states:
            continue
        rule=layout['scalar_properties'][field]
        atom=native_object_reader.at(documents[0],rule['path'])
        if not native_object_reader.plain_token(atom) or native.val(atom) not in ('0','1'):
            raise ValueError('Invalid native Subsystem default field: '+field)
        expected=extension_properties.scalar_value(layout['defaults'][field],rule,field)
        if atom.value!=expected:
            atom.value=expected
            changed=True
    return changed


def new_form_owner_state(body,key,base,*,compiled):
    """Validate the implicit state of a newly adopted form owner."""
    state=native_state(body,key)
    if state is None or state[2]!=base:
        raise ValueError('New form owner has a different native adoption binding: '+key)
    flags=state[3]
    identity=FORM_OWNER_ADOPTION_STATE
    order=list(flags)
    valid=(flags.get(identity)=='3' and BASE_OBJECT_STATE in flags
           and order.index(identity)<order.index(BASE_OBJECT_STATE))
    if valid:
        return None
    if not compiled or flags.get(identity) not in ('2','3') or BASE_OBJECT_STATE not in flags:
        raise ValueError('New form owner adoption state differs from the native declaration: '+key)
    return write_states(*state[:2],{identity:3})


def native_assignments(documents,key,kind,flags):
    if kind not in REFERENCE_TARGETS:
        return {}
    result={}
    atoms=assignment_atoms(documents,key,kind)
    for field in REFERENCE_TARGETS[kind].keys()-atoms.keys():
        if OWNER_STATES[kind][field] in flags:
            raise ValueError(f'Native adopted {kind} state has no assignment slot: {field} {key}')
    for field,atom in atoms.items():
        identity=native.val(atom).lower()
        state=flags.get(OWNER_STATES[kind][field])
        if state not in (None,'3') or state is None and identity!=native.ZERO:
            raise ValueError(f'Invalid native adopted {kind} {field} state: {key}')
        if state=='3':
            result[field]=identity
    if kind=='Task':
        native_object_reader.task_addressing_companions(documents,result.keys(),verify=True)
    return result


def assignment_atoms(documents,key,kind):
    if kind in native_object_reader.ASSIGNMENT_LAYOUTS:
        return native_object_reader.declaration_assignment_fields(documents,key,kind)
    fields=REFERENCE_TARGETS[kind]
    forms={role for role,target in fields.items() if target=='Form'}
    atoms=native_form_roles.assignment_atoms(documents,kind,key,forms)
    if extra:=fields.keys()-forms:
        atoms.update(native_object_reader.assignment_reference_atoms(documents,key,kind,extra))
    return atoms


def write_assignment_slots(documents,key,kind,values):
    atoms=assignment_atoms(documents,key,kind)
    if missing:=set(values)-atoms.keys():
        raise ValueError(f'Native adopted {kind} has no assignment slot: {min(missing)} {key}')
    for field,atom in atoms.items():
        atom.value=values.get(field,native.ZERO)


def transfer_owned_assignments(source,compiled,key,kind,changes):
    old,new=(native_state(body,key) for body in (source,compiled))
    if old is None or new is None or old[2]!=new[2]:
        raise ValueError('Adopted assignment owner changed its native binding: '+key)
    before,after=(native_assignments(state[0],key,kind,state[3]) for state in (old,new))
    atoms=assignment_atoms(old[0],key,kind)
    overrides={}
    for field,(prior,final) in changes.items():
        if before.get(field)!=prior or after.get(field)!=final:
            raise ValueError('Adopted assignment differs from the verified edit: '+key)
        atoms[field].value=final or native.ZERO
        if (prior is None)!=(final is None):
            overrides[OWNER_STATES[kind][field]]=None if final is None else '3'
    return write_states(old[0],old[1],overrides)


def transfer_subsystem_content(source,compiled,key):
    old,new=(native_state(body,key) for body in (source,compiled))
    if old is None or new is None or old[2]!=new[2]:
        raise ValueError('Subsystem Content changed the adoption binding: '+key)
    original,target=(native_object_reader.subsystem_content_field(state[0]) for state in (old,new))
    if native.render(original)==native.render(target):
        return source
    original[:]=target
    return native.text_bytes(old[0])


def write_assignments(documents,key,kind,values,*,previous=()):
    write_assignment_slots(documents,key,kind,values)
    if kind=='Task':
        reset=bool(set(previous)&{'MainAddressingAttribute','CurrentPerformer'})
        native_object_reader.task_addressing_companions(documents,values.keys(),reset=reset)


def xml_assignments(record):
    node,kind=record['node'],record['kind']
    overrides={}
    for field in REFERENCE_TARGETS.get(kind,()):
        states=[state.findtext(XR+'State') for state in node.findall(Q+'InternalInfo/'+XR+'PropertyState')
                if state.findtext(XR+'Property')==field]
        name=extension_assignments.declared(record,field=field)
        if states not in ([],['Extended']) or name and not states:
            raise ValueError(f'Invalid adopted {kind} {field} state: {record["id"]}')
        if states:
            overrides[field]=name
    return overrides


def feature_assignment(record, value):
    """Resolve the named addressing attribute against this Task's own XML."""
    for chain,identity in compiled_graph.named_features(record).items():
        if len(chain)==1 and chain[0][0]==Q+'AddressingAttribute':
            name=chain[0][1]
            path=f'Task.{record["name"]}.AddressingAttribute.{name}'
            if value in (identity,path):
                return identity,path,name
    raise ValueError('MainAddressingAttribute must reference an addressing attribute of this task: '+record['id'])


def valid_assignment_target(node,target_kind):
    if target_kind not in OWNED_REFERENCE_TARGETS:
        return True
    props=node.find(Q+'Properties')
    return (props is not None and props.findtext(Q+'ObjectBelonging') in (None,'Own')
            and (target_kind!='Template' or props.findtext(Q+'TemplateType')=='DataCompositionSchema'))


def assignment_id(record,inventory,field,name):
    if not name:
        return native.ZERO
    target_kind=REFERENCE_TARGETS[record['kind']][field]
    if target_kind=='AddressingAttribute':
        identity,path,_=feature_assignment(record,name)
        if name!=path:
            raise ValueError('Expected MainAddressingAttribute metadata path: '+record['id'])
        return identity
    if target_kind in OWNED_REFERENCE_TARGETS:
        parent=record['id']
        prefix=f'{record["kind"]}.{record["name"]}.{target_kind}.'
    else:
        parent=record['parent_id']
        prefix=target_kind+'.'
    candidates=[oid for oid,row in inventory.items() if row['kind']==target_kind
                and row['parent_id']==parent and name==prefix+row['name']
                and valid_assignment_target(row['node'],target_kind)]
    if len(candidates)!=1:
        raise ValueError(f'Extension {record["kind"]} {field} is not a registered {target_kind}: {record["id"]}')
    return candidates[0]


def verify_assignments(record,inventory,body):
    key,kind=record['id'],record['kind']
    state=native_state(body,key,record['name'])
    if state is None:
        raise ValueError('Invalid adopted assignment owner: '+key)
    docs,_,binding,flags=state
    if record['node'].findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')!=binding:
        raise ValueError('Adopted assignment owner refers to a different base object: '+key)
    expected={field:assignment_id(record,inventory,field,name) for field,name in xml_assignments(record).items()}
    if expected!=native_assignments(docs,key,kind,flags):
        raise ValueError(f'Extension {kind} assignments differ from their registered declarations: {key}')
    feature=expected.get('MainAddressingAttribute',native.ZERO)
    if feature!=native.ZERO:
        compiled_graph.common_identity(docs,feature,feature_assignment(record,feature)[2])
    return expected


def own_task_assignments(record, inventory, body):
    """Verify Task assignments stored directly, without adoption states."""
    key=record['id']
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    common=compiled_graph.common_identity(documents,key,record['name'])
    if native_object_reader.extension_registration_target(common) not in (None,native.ZERO):
        raise ValueError('Own Task has a native adoption binding: '+key)
    atoms=native_object_reader.declaration_assignment_fields(documents,key,'Task')
    expected={field:assignment_id(record,inventory,field,extension_assignments.declared(record,field=field))
              for field in atoms}
    if expected!={field:native.val(atom) for field,atom in atoms.items()}:
        raise ValueError('Own Task assignments differ from their registered declarations: '+key)
    feature=expected['MainAddressingAttribute']
    if feature!=native.ZERO:
        compiled_graph.common_identity(documents,feature,feature_assignment(record,feature)[2])
    return expected


def own_task_assignment_projection(source_files,target,source,before):
    """Project changed assignments while leaving the rest of the owner to the compiler."""
    paths={path for path in source_files.keys()&target.keys() if path.startswith('Tasks/')
           and path.endswith('.xml') and path.count('/')==1
           and not configuration_export.file_equal(path,source_files,target)}
    if not paths:
        return {},{},{}
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2]
             for files in (source_files,target))
    declarations,states,bodies={},{},{}
    with extension_image.open_records(source,before) as records:
        for key in old.keys()&new.keys():
            left,right=old[key],new[key]
            path=right['path']
            if (path not in paths or right['kind']!='Task' or left['path']!=path
                    or left['kind']!='Task' or left['parent_id']!=right['parent_id']
                    or any(row['node'].findtext(Q+'Properties/'+Q+'ObjectBelonging') not in (None,'Own')
                           for row in (left,right))):
                continue
            fields=REFERENCE_TARGETS['Task']
            names={field:extension_assignments.declared(right,field=field) for field in fields}
            changed={field for field in fields if extension_assignments.declared(left,field=field)!=names[field]}
            if not changed:
                continue
            previous=own_task_assignments(left,old,records[key])
            documents=native.Parser(records[key].decode('utf-8-sig')).documents()
            write_assignment_slots(documents,key,'Task',previous|dict.fromkeys(changed,native.ZERO))
            bodies[key]=native.text_bytes(documents)
            raw=target[path]
            root,_,node=extension_properties.declaration(raw,key,'Task',right['name'])
            assignments={field:assignment_id(right,new,field,value) for field,value in names.items()}
            values={node.find(Q+'Properties/'+Q+field) for field in changed if names[field]}
            for start,end in sorted(xml_compare.element_spans(raw,root,values).values(),reverse=True):
                opening=xml_compare.XML_START_TAG.match(raw,start).group()
                raw=raw[:start]+opening[:-1].rstrip()+b'/>'+raw[end:]
            declarations[path]=raw
            states[key]='Task',right['name'],None,(),assignments,{}
    return declarations,states,bodies


def preserve_own_task_assignment_context(previous,current,old,new,original,compiled):
    """Keep opaque companion cells of an existing own Task from the source."""
    key=current['id']
    if (previous is None or previous['kind']!='Task' or previous['path']!=current['path']
            or previous['parent_id']!=current['parent_id']
            or any(row['node'].findtext(Q+'Properties/'+Q+'ObjectBelonging') not in (None,'Own')
                   for row in (previous,current))
            or all(extension_assignments.declared(previous,field=field)==extension_assignments.declared(current,field=field)
                   for field in REFERENCE_TARGETS['Task'])):
        return None
    own_task_assignments(previous,old,original[key])
    own_task_assignments(current,new,compiled[key])
    source,target=(native.Parser(records[key].decode('utf-8-sig')).documents() for records in (original,compiled))
    slots=native_object_reader.TASK_ADDRESSING_COMPANION_SLOTS
    target[0][1][slots]=source[0][1][slots]
    return native.text_bytes(target)


def projection(key,rejection,raw):
    """Temporarily clear known overrides so ibcmd-rs can export the declaration."""
    path,property_id=rejection
    kind=OWNER_FOLDERS[path.partition('/')[0]] if path is not None else 'Task'
    state=native_state(raw,key,PurePosixPath(path).stem if path is not None else None)
    if state is None:
        return None
    docs,common,target,flags=state
    if property_id is not None and flags.get(property_id)!='3':
        return None
    dimensions=extension_task_addressing.native_projection(docs,key) if kind=='Task' else {}
    if path is None:
        if not dimensions:
            return None
        name=native.val(common[2])
        if not re.fullmatch(r'[^/\\.]+',name):
            raise ValueError('Invalid native Task name for resource projection: '+key)
        path=f'Tasks/{name}.xml'
    if dimensions:
        extension_task_addressing.set_dimensions(docs,key,{oid:(name,binding,None) for oid,(name,binding,_) in dimensions.items()})
    state_ids=OWNER_STATES[kind]
    names={identity:role for role,identity in state_ids.items()}
    roles=tuple(names[identity] for identity,value in flags.items() if identity in names and value=='3')
    if kind=='Task':
        roles=tuple(role for role in OWNER_STATES[kind] if role in roles)
    assignments=native_assignments(docs,key,kind,flags)
    feature=assignments.get('MainAddressingAttribute',native.ZERO)
    feature_name=native.val(compiled_graph.common_identity(docs,feature)[2]) if feature!=native.ZERO else None
    if assignments:
        write_assignments(docs,key,kind,{},previous=assignments)
    body=write_states(docs,common,dict.fromkeys(state_ids[role] for role in roles))
    return body,path,roles,target,assignments,feature_name,dimensions


def restore_xml(files,rows,key,proof):
    _,path,roles,target,assignments,feature_name,dimensions=proof
    row=rows[key]
    kind=OWNER_FOLDERS[path.partition('/')[0]]
    if row['disposition']!='supported' or row['outputs']!=[path]:
        raise ValueError('Projected CFE export omitted the adopted object: '+path)
    raw=files[path]
    root,_,node=extension_properties.declaration(raw,key,kind,PurePosixPath(path).stem)
    properties=node.find(Q+'Properties')
    if (properties.findtext(Q+'ObjectBelonging')!='Adopted'
            or properties.findtext(Q+'ExtendedConfigurationObject')!=target):
        raise ValueError('Projected CFE export changed the adoption binding: '+path)
    internal=node.find(Q+'InternalInfo')
    if internal is None:
        raise ValueError('Projected CFE export omitted the adopted object internal info: '+path)
    for role in roles:
        if any(state.findtext(XR+'Property')==role for state in internal.findall(XR+'PropertyState')):
            raise ValueError('Projected CFE export already contains an adopted resource state: '+path)
    elements=''.join(f'<xr:PropertyState xmlns:xr="{xml_namespaces.READABLE}"><xr:Property>{role}</xr:Property>'
                     '<xr:State>Extended</xr:State></xr:PropertyState>\n\t\t'
                     for role in roles).encode('utf-8')
    additions={internal:elements} if roles else {}
    if assignments:
        tags=[]
        record=dict(id=key,kind=kind,name=PurePosixPath(path).stem,node=node)
        for field in REFERENCE_TARGETS[kind]:
            if field not in assignments:
                continue
            if properties.find(Q+field) is not None:
                raise ValueError('Projected CFE export already contains an assignment: '+field)
            identity=assignments[field]
            name=render_assignment(files,rows,record,field,identity,feature_name)
            tags.append(f'<{field}>{escape(name)}</{field}>' if name else f'<{field}/>')
        additions[properties]=''.join(tags).encode('utf-8')
    spans=xml_compare.element_spans(raw,root,additions.keys())
    for node,(start,end) in sorted(spans.items(),key=lambda item:item[1],reverse=True):
        raw=insert_xml(raw,start,end,additions[node],path)
    if dimensions:
        raw=extension_task_addressing.restore_xml(files,rows,raw,key,dimensions)
    return path,raw


def render_assignment(files,rows,record,field,identity,feature_name):
    if identity==native.ZERO:
        return ''
    target_kind=REFERENCE_TARGETS[record['kind']][field]
    if target_kind=='AddressingAttribute':
        _,path,name=feature_assignment(record,identity)
        if name!=feature_name:
            raise ValueError('Projected CFE export changed the name of the assigned addressing attribute: '+identity)
        return path
    row=rows.get(identity,{})
    if target_kind in OWNED_REFERENCE_TARGETS:
        folder=f'{configuration_export.folder(record["kind"])}/{record["name"]}/{configuration_export.folder(target_kind)}'
        prefix=f'{record["kind"]}.{record["name"]}.{target_kind}.'
    else:
        folder=configuration_export.folder(target_kind)
        prefix=target_kind+'.'
    outputs=row.get('outputs',())
    if (row.get('disposition')!='supported' or len(outputs)!=1
            or PurePosixPath(outputs[0]).parent.as_posix()!=folder or outputs[0] not in files):
        raise ValueError(f'Projected CFE export omitted the assigned {target_kind}: {identity}')
    path,=outputs
    name=PurePosixPath(path).stem
    _,_,node=extension_properties.declaration(files[path],identity,target_kind,name)
    if target_kind in OWNED_REFERENCE_TARGETS and (not valid_assignment_target(node,target_kind)
            or name not in {child.text for child in record['node'].findall(Q+'ChildObjects/'+Q+target_kind)}):
        raise ValueError(f'Projected CFE export changed the assigned own {target_kind}: {identity}')
    return prefix+name


def insert_xml(raw,start,end,elements,path):
    if raw[end-2:end]==b'/>':
        name=raw[start+1:end-2].split(None,1)[0]
        return raw[:end-2]+b'>\n\t\t\t'+elements+b'</'+name+b'>'+raw[end:]
    closing=raw.rfind(b'</',start,end)
    if closing<0:
        raise ValueError('Expected a complete adopted object declaration: '+path)
    return raw[:closing]+elements+raw[closing:]


def state_nodes(node,kind):
    internal=node.find(Q+'InternalInfo')
    return {} if internal is None else {
        entry:entry.findtext(XR+'Property') for entry in internal.findall(XR+'PropertyState')
        if entry.findtext(XR+'Property') in OWNER_STATES[kind] and entry.findtext(XR+'State')=='Extended'
    }


def without_xml_states(raw,root,entries,fields=()):
    internal=root[0].find(Q+'InternalInfo')
    if not fields and entries and set(internal)==set(entries) and not any((value or '').strip()
            for value in (internal.text,*(entry.tail for entry in entries))):
        start,end=xml_compare.element_spans(raw,root,{internal})[internal]
        opening=xml_compare.XML_START_TAG.match(raw,start).end()
        return raw[:opening-1]+b'/>'+raw[end:]
    for start,end in sorted(xml_compare.element_spans(raw,root,set(entries)|set(fields)).values(),reverse=True):
        raw=raw[:start]+raw[end:]
    return raw


def mask_verified_edit(xml_bodies,native_bodies,key,name,kind):
    """Verify and mask the state changes before comparing the remaining body."""
    declarations=[extension_properties.declaration(raw,key,kind,name) for raw in xml_bodies]
    if not all(node.findtext(Q+'Properties/'+Q+'ObjectBelonging')=='Adopted' for _,_,node in declarations):
        return None
    entries=[state_nodes(node,kind) for _,_,node in declarations]
    old,new=(set(nodes.values()) for nodes in entries)
    edited=old^new
    dimension_changes=set()
    addressing_membership_changed=False
    if kind=='Task':
        before,after=(extension_task_addressing.xml_rows(node) for _,_,node in declarations)
        dimension_changes={oid for oid in before.keys()&after.keys() if before[oid][2:4]!=after[oid][2:4]}
        addressing_membership_changed=before.keys()!=after.keys()
    if not (edited or dimension_changes or addressing_membership_changed):
        return None
    state_ids=OWNER_STATES[kind]
    ids={state_ids[role] for role in edited}
    projected_xml=[]
    projected_bodies=[]
    for raw,body,(root,_,node),nodes in zip(xml_bodies,native_bodies,declarations,entries):
        state=native_state(body,key,name)
        if state is None:
            raise ValueError('Invalid native adopted resource states: '+key)
        docs,common,base,flags=state
        expected={state_ids[role] for role in nodes.values()}
        observed={identity for identity in state_ids.values() if flags.get(identity)=='3'}
        target=node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')
        if observed!=expected or len(nodes)!=len(expected) or base!=target:
            raise ValueError('Native adopted resource states differ from XML: '+key)
        if kind=='Task' and (addressing_membership_changed or edited & {'MainAddressingAttribute','CurrentPerformer'}):
            active=native_assignments(docs,key,kind,flags).keys()
            # Designer can leave either known companion pair when no assignment uses it.
            native_object_reader.task_addressing_companions(docs,active-edited,reset=True)
        xml=without_xml_states(raw,root,{entry for entry,role in nodes.items() if role in edited})
        if dimension_changes:
            dimensions=extension_task_addressing.native_rows(docs,key)
            extension_task_addressing.set_dimensions(docs,key,
                {oid:(dimensions[oid].name,dimensions[oid].binding,None) for oid in dimension_changes})
            xml=extension_task_addressing.project_xml(xml,key,dimension_changes)
        projected_xml.append(xml)
        projected_bodies.append(write_states(docs,common,dict.fromkeys(ids & observed)))
    return (*projected_xml,*projected_bodies)


def target_projection(files):
    declarations={}
    states={}
    resource_paths=set()
    standalone_modules={}
    inventory=None
    for path in files:
        kind=OWNER_FOLDERS.get(path.partition('/')[0])
        if kind is None or path.count('/')!=1 or not path.endswith('.xml'):
            continue
        raw=files[path]
        if b'Adopted' not in raw or b'PropertyState' not in raw and kind not in REFERENCE_TARGETS:
            continue
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            raise ValueError('Unsafe extension XML declaration')
        root=ElementTree.fromstring(raw)
        node=root.find(Q+kind)
        if node is None or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        entries=state_nodes(node,kind)
        key=compiled_graph.identifier(node.get('uuid'))
        assignments=xml_assignments(dict(kind=kind,id=key,node=node))
        dimensions={}
        if kind=='Task' and extension_task_addressing.xml_projection(node):
            if inventory is None:
                _,_,inventory,_=configuration_export.inventory(files.base,file_backed=True,files=files)
            dimensions=extension_task_addressing.resolved_dimensions(inventory[key],inventory)
        if not (entries or dimensions):
            continue
        if len(set(entries.values()))!=len(entries):
            raise ValueError('Duplicate adopted resource state: '+path)
        base=compiled_graph.identifier(node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject'))
        if key in states or key==base:
            raise ValueError('Invalid adopted object identity: '+path)
        fields=()
        if assignments:
            if inventory is None:
                _,_,inventory,_=configuration_export.inventory(files.base,file_backed=True,files=files)
            assignments={field:assignment_id(inventory[key],inventory,field,name) for field,name in assignments.items()}
            fields=[child for child in node.find(Q+'Properties') if child.tag.removeprefix(Q) in assignments]
        states[key]=kind,PurePosixPath(path).stem,base,tuple(entries.values()),assignments,dimensions
        declaration=without_xml_states(raw,root,entries,fields)
        declarations[path]=extension_task_addressing.project_xml(declaration,key,dimensions) if dimensions else declaration
        routes=OWNER_ROUTES.get(kind,{})
        for role in entries.values():
            if role not in routes:
                continue
            route=routes[role]
            resource=path[:-4]+'/'+route['path']
            if kind in INHERITED_MODULE_OWNER_FIELDS and route['codec']=='Module':
                if resource not in files:
                    raise ValueError('Adopted module state requires its BSL: '+resource)
                standalone_modules[resource]=key+route['suffix']
            else:
                resource_paths.add(resource)
    return declarations,states,resource_paths,standalone_modules


def removed_common_module_source(files,name,key,base):
    """Avoid the compiler's own CommonModule property reader on removal."""
    path=f'CommonModules/{name}.xml'
    if path not in files or path[:-4]+'/Ext/Module.bsl' in files:
        return None
    raw=files[path]
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Unsafe extension XML declaration')
    root=ElementTree.fromstring(raw)
    node=root.find(Q+'CommonModule')
    if (root.tag!=Q+'MetaDataObject' or len(root)!=1 or node is None or node.get('uuid')!=key
            or node.findtext(Q+'Properties/'+Q+'Name')!=name
            or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted'
            or node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')!=base
            or state_nodes(node,'CommonModule')):
        return None
    return key+next(row['suffix'] for row in native_streams.routes('CommonModule').values()
                    if row['codec']=='Module' and row['path']=='Ext/Module.bsl')


def source_projection(source,image,files):
    """Use the verified root collections to find active source states."""
    updates={}
    removed_streams=set()
    standalone_declarations=set()
    classes={metadata_identifiers.class_id(kind):kind for kind in OWNER_STATES}
    markers={kind:tuple(identity.encode('ascii') for identity in ids.values()) for kind,ids in OWNER_STATES.items()}
    with extension_image.open_records(source,image) as records:
        root=records[image.manifest.root_id]
        if not any(class_id.encode('ascii') in root for class_id in classes):
            return updates,removed_streams,standalone_declarations
        docs=native.Parser(root.decode('utf-8-sig')).documents()
        groups=native_object_reader.stored_collections(docs,'Configuration',classes)
        for class_id,key in ((class_id,oid) for class_id in classes for oid in groups.get(class_id,())):
            raw=records[key]
            kind=classes[class_id]
            if kind!='Task' and not any(marker in raw for marker in markers[kind]):
                continue
            state=native_state(raw,key)
            if state is None:
                continue
            docs,common,base,flags=state
            assignments=native_assignments(docs,key,kind,flags)
            if assignments:
                write_assignments(docs,key,kind,{},previous=assignments)
            omitted={identity for identity in OWNER_STATES[kind].values() if flags.get(identity)=='3'}
            dimensions=extension_task_addressing.native_projection(docs,key) if kind=='Task' else {}
            if dimensions:
                extension_task_addressing.set_dimensions(docs,key,
                    {oid:(name,binding,None) for oid,(name,binding,_) in dimensions.items()})
            if omitted or dimensions:
                updates[key]=write_states(docs,common,dict.fromkeys(omitted))
                if kind in INHERITED_MODULE_OWNER_FIELDS:
                    name=native.val(common[2])
                    standalone_declarations.add(f'{configuration_export.folder(kind)}/{name}.xml')
                    removed_streams.update(key+route['suffix'] for route in OWNER_ROUTES[kind].values()
                                           if route['codec']=='Module' and key+route['suffix'] in records)
                if class_id==metadata_identifiers.class_id('CommonModule'):
                    stream=removed_common_module_source(files,native.val(common[2]),key,base)
                    if stream is not None and stream in records:
                        removed_streams.add(stream)
    return updates,removed_streams,standalone_declarations


def install_states(candidate,image,states,target,*,original,modules=None):
    updates=dict(modules or {})
    with extension_image.open_records(candidate,image) as records:
        for key,(kind,name,base,roles,assignments,dimensions) in states.items():
            if base is None:
                docs=native.Parser(records[key].decode('utf-8-sig')).documents()
                common=compiled_graph.common_identity(docs,key,name)
                if native_object_reader.extension_registration_target(common) not in (None,native.ZERO):
                    raise ValueError('Compiled CFE changed the own Task binding: '+key)
                write_assignment_slots(docs,key,kind,assignments)
                updates[key]=native.text_bytes(docs)
                continue
            state=native_state(records[key],key,name)
            if state is None or state[2]!=base:
                raise ValueError('Compiled CFE changed the adoption binding: '+key)
            docs,common,_,flags=state
            if assignments:
                if native_assignments(docs,key,kind,flags):
                    raise ValueError('Compiled CFE already contains assignment overrides: '+key)
                write_assignments(docs,key,kind,assignments)
            if dimensions:
                if extension_task_addressing.native_projection(docs,key):
                    raise ValueError('Compiled CFE already contains addressing dimension assignments: '+key)
                extension_task_addressing.set_dimensions(docs,key,dimensions)
            state_ids=OWNER_STATES[kind]
            overrides={state_ids[role]:3 for role in roles}
            ordered_states={state_ids[field] for field,target_kind in REFERENCE_TARGETS.get(kind,{}).items()
                            if target_kind in OWNED_REFERENCE_TARGETS}
            ordered_states.update(state_ids[role] for role,route in OWNER_ROUTES.get(kind,{}).items()
                                  if route['codec']=='Module')
            previous=native_state(original[key],key) if ordered_states and key in original else None
            same_binding=previous is not None and previous[2]==base
            if (same_binding and previous[3].get(FORM_OWNER_ADOPTION_STATE)=='3'
                    and flags.get(FORM_OWNER_ADOPTION_STATE)=='2'):
                overrides[FORM_OWNER_ADOPTION_STATE]=3
            update_states(common,overrides)
            if same_binding and ordered_states & (previous[3].keys()|overrides.keys()):
                slots={identity:(index,1) for index,identity in enumerate(previous[3])}
                if BASE_OBJECT_STATE in slots:
                    before_base=(slots[BASE_OBJECT_STATE][0],0)
                    slots.update(dict.fromkeys(BEFORE_BASE_STATES-slots.keys(),before_base))
                pairs=sorted(zip(common[7:-2:2],common[8:-2:2]),
                             key=lambda pair:slots.get(native.val(pair[0]),(len(previous[3]),1)))
                common[7:-2]=[item for pair in pairs for item in pair]
            updates[key]=native.text_bytes(docs)
    return extension_image.install_records(candidate,image,target,updates)
