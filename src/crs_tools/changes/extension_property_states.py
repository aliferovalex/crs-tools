"""Verify resource and assignment overrides on adopted CFE objects."""
from pathlib import PurePosixPath
from typing import NamedTuple, Optional
import re
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from crs_tools.changes.extension_registration import (
    STATE_IDS, BASE_OBJECT_STATE, SUBSYSTEM_COLLECTION_STATE,
    FORM_OWNER_ADOPTION_KINDS, FORM_OWNER_ADOPTION_STATE, BEFORE_BASE_STATES,
    FAILED_PROPERTY, register_adoption, registration_flags,
    update_states, xdto_namespace_field, insert_xml,
)
from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD as Q, XR
from crs_tools.exports import configuration_inventory
from crs_tools.compiler.export_xml import declared_assignment
from crs_tools.changes import extension_image
from crs_tools.changes import extension_data
from crs_tools.changes import extension_task_addressing
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_features
from crs_tools.metadata.forms import native_form_roles
from crs_tools.metadata.forms.native_form_profiles import role_profiles
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_object_reader
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.runtime import platform_profiles
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


TEMPLATE_OWNERS={'CommonTemplate','Template'}
XDTO_NAMESPACE_STATE='c8a6c337-57d5-479f-84c5-76c73e6761ee'
XDTO_PACKAGE_STATE='2153da00-9515-40fd-b57e-39adf28c839f'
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
    **{kind:{role:'Form' for role in role_profiles()[kind]['properties'] if role in STATE_IDS}
       for kind in ('Catalog','Document','Report','DataProcessor')},
    'BusinessProcess':{'Task':'Task'},
    'Task':{'Addressing':'InformationRegister','MainAddressingAttribute':'AddressingAttribute',
            'CurrentPerformer':'SessionParameter'},
}
REFERENCE_TARGETS['Report']['MainDataCompositionSchema']='Template'
OWNED_REFERENCE_TARGETS={'Form','Template'}
OWNER_STATES={kind:{role:STATE_IDS[role] for role in routes} for kind,routes in OWNER_ROUTES.items()}
for kind,references in REFERENCE_TARGETS.items():
    OWNER_STATES.setdefault(kind,{}).update({role:STATE_IDS[role] for role in references})
OWNER_STATES['SettingsStorage']['ManagerModule']='0c8cad23-bf8c-468e-b49e-12f1927c048b'
for kind in TEMPLATE_OWNERS:
    OWNER_STATES[kind]={'Template':STATE_IDS['Template']}
OWNER_FOLDERS={metadata_structure.folder(kind):kind for kind in OWNER_STATES}
# These borrowed declarations omit properties required by ibcmd's full module
# compiler. Their BSL can still be packed without materializing those properties.
INHERITED_MODULE_OWNER_FIELDS={'Constant':'Type','CommonCommand':'Group'}
INHERITED_TEMPLATE=re.compile(
    r'adopted header ([0-9a-f-]{36}) has an unknown property entry '+STATE_IDS['Template']+r',0'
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
        xml_namespaces.check_declarations(raw,'Unsafe extension XML declaration')
        document=ElementTree.fromstring(raw)
        node=document.find(Q+kind)
        if node is None or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        states=[state.findtext(XR+'State') for state in node.findall(Q+'InternalInfo/'+XR+'PropertyState')
                if state.findtext(XR+'Property')==role]
        if states!=['Extended']:
            raise ValueError('Adopted '+kind+' '+route['codec'].lower()+' requires an Extended property state: '+path)


def property_owner(path):
    parts=path.split('/')
    if any(part in ('','.','..') for part in parts) or '\\' in path:
        return None
    if len(parts)==2:
        return 'XDTOPackage' if parts[0]==metadata_structure.folder('XDTOPackage') else OWNER_FOLDERS.get(parts[0])
    if len(parts)==4 and parts[2]==metadata_structure.folder('Template'):
        return 'Template'
    return None


class PropertyProjection(NamedTuple):
    path: Optional[str]
    property_id: Optional[str]
    state: Optional[str]=None
    child: Optional[str]=None


def rejected_property(key,row):
    message=row.get('message') or ''
    match=INHERITED_TEMPLATE.fullmatch(message)
    if match and match[1]==key and row.get('part_count')==1 and not row.get('outputs'):
        return PropertyProjection(None,STATE_IDS['Template'])
    match=FAILED_PROPERTY.fullmatch(message)
    if not match:
        return None
    path,kind,oid,prop,state=match.groups()
    owner=property_owner(path)
    if (owner=='Task' and kind=='AddressingAttribute' and oid!=key
            and prop==extension_task_addressing.STATE_ID and state in (None,'3')):
        return PropertyProjection(path,None,state,oid)
    if owner==kind and oid==key:
        xdto=kind=='XDTOPackage'
        identities={XDTO_NAMESPACE_STATE,XDTO_PACKAGE_STATE} if xdto else OWNER_STATES[kind].values()
        if prop in identities and state in (None,'2' if xdto else '3'):
            return PropertyProjection(path,prop,state)
    return None


def inherited_template_paths(records,root,ids,rows):
    """Resolve unrendered inherited templates through their native collections."""
    parents={kind for kind,_,storage in metadata_structure.parents_of('Template') if storage=='stored_name'}
    roots={row['item_class_id']:row['item_type'] for row in metadata_structure.profile('Configuration')['collections']
           if row.get('item_class_id') and row['item_type'] in parents}
    common_class=metadata_identifiers.class_id('CommonTemplate')
    template_class=metadata_identifiers.class_id('Template')
    root_docs=native.Parser(records[root].decode('utf-8-sig')).documents()
    groups=native_object_reader.stored_collections(root_docs,'Configuration',roots.keys()|{common_class})
    paths={}
    affected={}

    def register(oid,prefix):
        state=native_state(records[oid],oid)
        if oid in paths or state is None or state[3].get(STATE_IDS['Template'])!='0' or oid+'.0' in records:
            raise ValueError('Unverified inherited extension template: '+oid)
        name=native_asset_owners.asset_component(native.val(state[1][2]))
        paths[oid]=prefix+'/'+name+'.xml'

    for oid in ids.intersection(groups.get(common_class,())):
        register(oid,metadata_structure.folder('CommonTemplate'))
    for cls,kind in roots.items():
        for owner in groups.get(cls,()):
            raw=records[owner]
            if not any(oid.encode('ascii') in raw for oid in ids):
                continue
            owner_state=native_state(raw,owner)
            if owner_state is None:
                continue
            children=native_object_reader.stored_collections(owner_state[0],kind,{template_class})
            selected=ids.intersection(children.get(template_class,()))
            if not selected:
                continue
            name=native_asset_owners.asset_component(native.val(owner_state[1][2]))
            prefix=f'{metadata_structure.folder(kind)}/{name}/{metadata_structure.folder("Template")}'
            for oid in selected:
                register(oid,prefix)
            row=rows[owner]
            if row['disposition']=='opaque' and 'stage owner_graph_owned_child,' in row['message'] and row['message'].endswith('role template)'):
                affected[owner]=prefix.rsplit('/',1)[0]+'.xml'
    if paths.keys()!=ids:
        raise ValueError('Missing native inherited extension template owner: '+min(ids-paths.keys()))
    row=rows[root]
    if row['disposition']=='opaque' and row['message'].endswith('stage legacy_option_none, signature object_code_missing)'):
        affected[root]='Configuration.xml'
    return paths,affected


def opaque_task(row):
    return (row.get('disposition')=='opaque' and row.get('part_count')==1 and not row.get('outputs')
            and row.get('logical_name')==row.get('logical_key')
            and 'metadata_source.task.unknown.legacy_option_none' in (row.get('message') or ''))


def native_state(raw,key,name=None,*,allow_by_name=False):
    """Validate the shared native registrations of an adopted object."""
    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    common=native_identity.common_identity(docs,key,name)
    target=native_identity.extension_registration_target(common)
    if ([native.render(value) for value in (common[0],*common[1][:2])]!=['3','1','0']
            or target in (None,key) or target==native.ZERO and not allow_by_name):
        return None
    flags=registration_flags(common)
    if flags is None:
        return None
    return docs,common,target,flags


def inactive_stream(record, suffix, files, native_records, platform):
    """Prove that a retained stream has no override in this platform export."""
    kind = record['kind']
    if kind not in ('Catalog', 'Document', 'Template'):
        return False
    route = native_streams.routes(kind).get(suffix)
    if not route or route['codec'] not in ('Module', 'Template'):
        return False
    node, oid = record['node'], record['id']
    props = node.find(Q+'Properties')
    if props is None or props.findtext(Q+'ObjectBelonging') != 'Adopted':
        return False
    if kind == 'Template':
        if props.findtext(Q+'TemplateType') != 'DataCompositionSchema':
            return False
        path = native_streams.export_path(record, route)
        if path in files or not native_records[oid+suffix]:
            return False
        return bool(verify_template_override(record, native_records[oid], False, platform))
    role = PurePosixPath(route['path']).stem
    if role not in ('ObjectModule', 'ManagerModule'):
        return False
    path = native_streams.export_path(record, route)
    if (path in files or str(PurePosixPath(path).with_suffix('.bin')) in files
            or props.find(Q+'ExtendedConfigurationObject') is not None
            or any(row.findtext(XR+'Property') == role for row in node.findall(Q+'InternalInfo/'+XR+'PropertyState'))):
        return False
    state = native_state(native_records[oid], oid, record['name'], allow_by_name=True)
    return bool(state and state[2] == native.ZERO and OWNER_STATES[kind][role] not in state[3])


def verify_template_override(record,body,has_resource,platform):
    """Verify that the template's adoption state accounts for its whole resource."""
    props=record['node'].find(Q+'Properties')
    if props.findtext(Q+'ObjectBelonging')!='Adopted':
        return None
    oid=record['id']
    states=[row.findtext(XR+'State') for row in record['node'].findall(Q+'InternalInfo/'+XR+'PropertyState')
            if row.findtext(XR+'Property')=='Template']
    native_state_result=native_state(body,oid,record['name'])
    if (native_state_result is None or states!=(['Extended'] if has_resource else [])
            or native_state_result[3].get(STATE_IDS['Template'])!=('3' if has_resource else '0')
            or props.findtext(Q+'ExtendedConfigurationObject')!=native_state_result[2]):
        raise ValueError('Adopted template resource state or binding differs from the native declaration: '+oid)
    template_type=native_streams.TEMPLATE_TYPES.get(native.val(
        native_streams.template_content_field(record['kind'],native_state_result[0])))
    if not template_type or props.findtext(Q+'TemplateType')!=template_type:
        raise ValueError('Adopted template type differs from its native declaration: '+oid)
    if has_resource and template_type!='SpreadsheetDocument' and platform_profiles.version_parts(platform)[:3]<(8,5,1):
        raise ValueError('Adopted '+template_type+' override requires platform 8.5.1 or newer: '+oid)
    return native_state_result[2]


def adopt_template(record,body,has_resource,platform):
    """Install the evidenced registration on a compiler-built own declaration."""
    key=record['id']
    binding=extension_data.adoption_bindings(record)[key]
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    common=native_identity.common_identity(documents,key,record['name'])
    register_adoption(common,binding,{
        STATE_IDS['Template']:3 if has_resource else 0,FORM_OWNER_ADOPTION_STATE:3,BASE_OBJECT_STATE:2})
    adopted=native.native_body_bytes(documents)
    verify_template_override(record,adopted,has_resource,platform)
    return adopted


def write_states(docs,common,overrides,*,render_body=native.text_bytes):
    update_states(common,overrides)
    return render_body(docs)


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


def restore_inherited_defaults(fields,defaults,error):
    changed=False
    for index,value in defaults:
        atom=fields[index]
        expected=str(value)
        if not native_object_reader.plain_token(atom) or native.val(atom) not in ('0',expected):
            raise ValueError(error)
        if atom.value!=expected:
            atom.value=expected
            changed=True
    return changed


def restore_inherited_register_field(entry,declaration,shape,numeric):
    """Canonicalize the compiler's empty type and CheckValue adoption marker."""
    oid=native_identity.identifier(declaration.get('uuid',''))
    name=declaration.findtext(Q+'Properties/'+Q+'Name')
    base=native_identity.identifier(declaration.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject',''))
    error='Invalid native inherited register field: '+oid
    if len(entry)!=2 or not isinstance(entry[0],list):
        raise ValueError(error)
    row=entry[0]
    revision,size,*defaults=shape
    if (len(row)!=size or not native_object_reader.plain_token(row[0],str(revision))
            or not isinstance(row[1],list) or len(row[1])!=23
            or not native_object_reader.plain_token(row[1][0],'27')):
        raise ValueError(error)
    common=native_identity.common_identity(entry,oid,name)
    flags=registration_flags(common)
    if (native_identity.extension_registration_target(common)!=base or base in (oid,native.ZERO)
            or flags is None or flags.get(BASE_OBJECT_STATE)!='2'):
        raise ValueError(error)
    if declaration.findall(Q+'InternalInfo/'+XR+'PropertyState') or declaration.find(Q+'Properties/'+Q+'Type') is not None:
        return False
    marker=FORM_OWNER_ADOPTION_STATE
    if flags.keys()!={BASE_OBJECT_STATE,marker} or flags[marker] not in ('2','3'):
        raise ValueError(error)
    pattern=native_features.attribute_pattern(entry)
    arm=['N',10,0,0] if numeric else ['S',10,1]
    placeholder=[native.atom(arm[0],quoted=True),*(native.atom(value) for value in arm[1:])]
    if len(pattern)>1 and native.render(pattern[1:])!=native.render([placeholder]):
        raise ValueError(error)
    changed=restore_inherited_defaults(row,((index,1) for index in defaults),error)
    if len(pattern)==1:
        pattern.append(placeholder)
        changed=True
    if flags[marker]!='3' or list(flags)!=[marker,BASE_OBJECT_STATE]:
        update_states(common,{marker:3})
        changed=True
    return changed


def restore_inherited_register_rows(entries,children,profile,group,owner,*,retained=()):
    if tuple(native_features.attribute_id(entry) for entry in entries)!=tuple(node.get('uuid') for node in children):
        raise ValueError('Native register field identities or order differ from XML: '+owner)
    changed=False
    numeric=group=='Resource' and profile.get('numeric_resource',False)
    for entry,node in zip(entries,children):
        if node.get('uuid') not in retained and node.findtext(Q+'Properties/'+Q+'ObjectBelonging')=='Adopted':
            changed=restore_inherited_register_field(entry,node,profile['inline_rows'][group],numeric) or changed
    return changed


def new_register_adoption_defaults(body,key,kind,declaration,platform):
    """Verify inherited register fields that XML reverse export cannot distinguish."""
    from crs_tools.metadata import native_object_profiles

    layout=native_object_profiles.layout(kind,platform)
    profile=layout['register_adoption']
    groups={group:declaration.findall(Q+'ChildObjects/'+Q+group) for group in profile['inline_rows']}
    belonging=Q+'Properties/'+Q+'ObjectBelonging'
    if not any(node.findtext(belonging)=='Adopted' for children in groups.values() for node in children):
        return None
    base=declaration.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')
    state=native_state(body,key,declaration.findtext(Q+'Properties/'+Q+'Name'))
    if state is None or state[2]!=base or state[3].get(BASE_OBJECT_STATE)!='2':
        raise ValueError('New register has a different native adoption binding: '+key)
    documents=state[0]
    header=register_adoption_header(documents,profile,key)
    rows=extension_data.verified_data_collections(documents,groups,None,layout,key,kind)
    changed=restore_inherited_defaults(header,((int(index),value) for index,value in profile['defaults'].items()),
                                       'Invalid native inherited register defaults: '+key)
    for group,children in groups.items():
        changed=restore_inherited_register_rows(rows[group][2:],children,profile,group,key) or changed
    return native.native_body_bytes(documents) if changed else None


def register_adoption_header(documents,profile,key):
    definition,=documents
    size,header_size,revision,collections=profile['shape']
    error='Invalid native inherited register layout: '+key
    if (len(definition)!=size or not native_object_reader.plain_token(definition[0],'1')
            or len(definition[1])!=header_size or not native_object_reader.plain_token(definition[1][0],str(revision))
            or not native_object_reader.plain_token(definition[2],str(collections))):
        raise ValueError(error)
    return definition[1]


def new_form_owner_state(body,key,base,kind,*,compiled,main_cf=None,platform=None):
    """Validate the implicit state of a newly adopted form owner."""
    state=native_state(body,key)
    if state is None or state[2]!=base:
        raise ValueError('New form owner has a different native adoption binding: '+key)
    flags=state[3]
    identity=FORM_OWNER_ADOPTION_STATE
    only_binding=False
    if flags=={BASE_OBJECT_STATE:'2'}:
        form_class=metadata_identifiers.class_id(kind+'Form')
        forms=native_object_reader.stored_collections(state[0],kind,{form_class}).get(form_class,())
        only_binding=not forms and not native_assignments(state[0],key,kind,flags)
    order=list(flags)
    needs_activation=not only_binding and not (flags.get(identity)=='3' and BASE_OBJECT_STATE in flags
                                              and order.index(identity)<order.index(BASE_OBJECT_STATE))
    if needs_activation:
        if not compiled or flags.get(identity) not in ('2','3') or BASE_OBJECT_STATE not in flags:
            raise ValueError('New form owner adoption state differs from the native declaration: '+key)
        update_states(state[1],{identity:3})
    if compiled and main_cf is not None and kind in FORM_OWNER_ADOPTION_KINDS and flags.get(BASE_OBJECT_STATE)=='2':
        form_states={STATE_IDS[role] for role in REFERENCE_TARGETS[kind]}
        if flags.keys()<=(form_states|{BASE_OBJECT_STATE,identity}):
            from crs_tools.changes.extension_inherited_fields import restore
            return restore(main_cf,body,key,base,*state[:2],platform,kind)
    if only_binding and compiled:
        raise ValueError('Inherited native values of a new adopted '+kind+' require resource_cf: '+key)
    return native.text_bytes(state[0]) if needs_activation else None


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


def transfer_assignments(source,compiled,key,kind,changes):
    old,new=(native_state(body,key) for body in (source,compiled))
    if old is None or new is None or old[2]!=new[2]:
        raise ValueError('Adopted assignment owner changed its native binding: '+key)
    before,after=(native_assignments(state[0],key,kind,state[3]) for state in (old,new))
    values=before.copy()
    overrides={}
    for field,(prior,final) in changes.items():
        if before.get(field)!=prior or after.get(field)!=final:
            raise ValueError('Adopted assignment differs from the verified edit: '+key)
        if final is None:
            values.pop(field,None)
        else:
            values[field]=final
        if (prior is None)!=(final is None):
            overrides[OWNER_STATES[kind][field]]=None if final is None else '3'
    write_assignments(old[0],key,kind,values,previous=before)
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
        name=declared_assignment(record,field=field)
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
        native_identity.common_identity(docs,feature,feature_assignment(record,feature)[2])
    return expected


def own_task_assignments(record, inventory, body):
    """Verify Task assignments stored directly, without adoption states."""
    key=record['id']
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    common=native_identity.common_identity(documents,key,record['name'])
    if native_identity.extension_registration_target(common) not in (None,native.ZERO):
        raise ValueError('Own Task has a native adoption binding: '+key)
    atoms=native_object_reader.declaration_assignment_fields(documents,key,'Task')
    expected={field:assignment_id(record,inventory,field,declared_assignment(record,field=field))
              for field in atoms}
    if expected!={field:native.val(atom) for field,atom in atoms.items()}:
        raise ValueError('Own Task assignments differ from their registered declarations: '+key)
    feature=expected['MainAddressingAttribute']
    if feature!=native.ZERO:
        native_identity.common_identity(documents,feature,feature_assignment(record,feature)[2])
    return expected


def own_task_assignment_projection(source_files,target,source,before):
    """Project changed assignments while leaving the rest of the owner to the compiler."""
    paths={path for path in source_files.keys()&target.keys() if path.startswith('Tasks/')
           and path.endswith('.xml') and path.count('/')==1
           and not configuration_inventory.file_equal(path,source_files,target)}
    if not paths:
        return {},{},{}
    old,new=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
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
            names={field:declared_assignment(right,field=field) for field in fields}
            changed={field for field in fields if declared_assignment(left,field=field)!=names[field]}
            if not changed:
                continue
            previous=own_task_assignments(left,old,records[key])
            documents=native.Parser(records[key].decode('utf-8-sig')).documents()
            write_assignment_slots(documents,key,'Task',previous|dict.fromkeys(changed,native.ZERO))
            bodies[key]=native.text_bytes(documents)
            raw=target[path]
            root,_,node=extension_data.declaration(raw,key,'Task',right['name'])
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
            or all(declared_assignment(previous,field=field)==declared_assignment(current,field=field)
                   for field in REFERENCE_TARGETS['Task'])):
        return None
    own_task_assignments(previous,old,original[key])
    own_task_assignments(current,new,compiled[key])
    source,target=(native.Parser(records[key].decode('utf-8-sig')).documents() for records in (original,compiled))
    slots=native_object_reader.TASK_ADDRESSING_COMPANION_SLOTS
    target[0][1][slots]=source[0][1][slots]
    return native.text_bytes(target)


def project_xdto_namespace(documents,common,flags,property_id):
    if (flags.get(XDTO_NAMESPACE_STATE)!='2' or flags.get(property_id)!='2'
            or flags.get(XDTO_PACKAGE_STATE) not in (None,'2')):
        return None
    field=xdto_namespace_field(documents,common)
    return field.value if field is not None and field.value else None


def xdto_xml_binding(raw,key,name):
    root,_,node=extension_data.declaration(raw,key,'XDTOPackage',name)
    props=node.find(Q+'Properties')
    namespace=props.findall(Q+'Namespace')
    binding=props.findall(Q+'ExtendedConfigurationObject')
    if (props.findtext(Q+'ObjectBelonging')!='Adopted' or len(namespace)!=1 or len(binding)!=1
            or any(field.attrib or len(field) or not field.text for field in [*namespace,*binding])):
        raise ValueError('Invalid adopted XDTO declaration: '+key)
    return root,native_identity.identifier(binding[0].text),namespace[0]


def verified_xdto_state(raw,body,key,name,kind,present):
    state=native_state(body,key,name) if kind=='XDTOPackage' else None
    if state is None:
        raise ValueError('XDTO schema requires a retained adoption: '+key)
    root,binding,field=xdto_xml_binding(raw,key,name)
    docs,common,target,flags=state
    namespace=project_xdto_namespace(docs,common,flags,XDTO_NAMESPACE_STATE)
    if (flags.get(XDTO_PACKAGE_STATE)!=('2' if present else None)
            or target!=binding or namespace!=field.text):
        raise ValueError('Native XDTO schema state or namespace differs from the verified declaration: '+key)
    return docs,common,root,field


def mask_xdto_schema_edit(xml_bodies,native_bodies,key,name,kind,presence):
    """Prove the controlled schema slot and mask just that state for body comparison."""
    masked=[]
    for raw,body,present in zip(xml_bodies,native_bodies,presence):
        docs,common,*_=verified_xdto_state(raw,body,key,name,kind,present)
        masked.append(write_states(docs,common,{XDTO_PACKAGE_STATE:None}))
    return (*xml_bodies,*masked)


def retained_xdto_projection(key,path,body,raw,present,desired):
    projected=projection(key,PropertyProjection(path,XDTO_NAMESPACE_STATE),body)
    if projected is None:
        return None
    docs,common,root,namespace=verified_xdto_state(raw,body,key,PurePosixPath(path).stem,'XDTOPackage',present)
    result=(write_states(docs,common,{XDTO_PACKAGE_STATE:'2' if desired else None},
                         render_body=native.matching_body_writer(body,docs)) if present!=desired else None)
    return projected[0],without_xml_states(raw,root,(),(namespace,)),result


def adopted_xdto_inputs(files,existing,main_cf,*,donor):
    """Prove XML adoptions independently of the compiler's choice of route."""
    packages={}
    projections={}
    for path in files:
        if not (path.startswith('XDTOPackages/') and path.count('/')==1 and path.endswith('.xml')):
            continue
        raw=files[path]
        xml_compare.document(raw.decode('utf-8-sig'))
        node=ElementTree.fromstring(raw).find(Q+'XDTOPackage')
        if node is None or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        key=native_identity.identifier(node.get('uuid'))
        if key in packages:
            raise ValueError('Duplicate adopted XDTO identity: '+key)
        if key not in existing and main_cf is None and not donor:
            raise ValueError('First XDTO adoption requires main_cf: '+path)
        name=PurePosixPath(path).stem
        root,binding,namespace=xdto_xml_binding(raw,key,name)
        if binding in (key,native.ZERO):
            raise ValueError('Invalid main XDTO binding: '+key)
        resource=path[:-4]+'/Ext/Package.bin'
        if main_cf is not None:
            main_cf.verify_xdto(binding,name,namespace.text,files[resource] if resource in files else None)
        packages[key]=(path,resource)
        if key not in existing and not donor:
            controls=(name,binding,namespace.text,resource in files)
            projections[key]=(path,without_xml_states(raw,root,(),(namespace,)),controls)
    return packages,projections


def verify_xdto_result(packages,files,candidate,image):
    if not packages:
        return
    with extension_image.open_records(candidate,image) as records:
        for key,(path,resource) in packages.items():
            stream=key+'.0'
            present=resource in files
            if (key not in records or present!=(stream in records)
                    or present and records[stream]!=files[resource]):
                raise ValueError('Compiled XDTO schema differs from the requested stream: '+key)
            verified_xdto_state(files[path],records[key],key,PurePosixPath(path).stem,'XDTOPackage',present)


def restore_first_xdto_controls(body,key,name,binding,namespace,has_schema):
    state=native_state(body,key,name)
    if state is None:
        raise ValueError('Compiler omitted the XDTO adoption: '+key)
    docs,common,target,flags=state
    field=xdto_namespace_field(docs,common)
    if (target!=binding or flags!={BASE_OBJECT_STATE:'2',FORM_OWNER_ADOPTION_STATE:'2'}
            or field is None or field.value):
        raise ValueError('Unexpected compiler XDTO registration: '+key)
    render_body=native.matching_body_writer(body,docs)
    field.value=namespace
    registration,=(value for marker,value in zip(common[7:-2:2],common[8:-2:2])
                   if native.val(marker)==FORM_OWNER_ADOPTION_STATE)
    registration.value='3'
    values={XDTO_NAMESPACE_STATE:'2'}
    if has_schema:
        values[XDTO_PACKAGE_STATE]='2'
    return write_states(docs,common,values,render_body=render_body)


def projection(key,rejection,raw):
    """Temporarily clear known overrides so ibcmd-rs can export the declaration."""
    path,property_id,reported,child=rejection
    kind=property_owner(path) if path is not None else 'Task'
    state=native_state(raw,key,PurePosixPath(path).stem if path is not None else None)
    if state is None:
        return None
    docs,common,target,flags=state
    if property_id is not None and reported is not None and flags.get(property_id)!=reported:
        return None
    if kind=='XDTOPackage':
        namespace=project_xdto_namespace(docs,common,flags,property_id)
        if namespace is None:
            return None
        has_package=XDTO_PACKAGE_STATE in flags
        body=write_states(docs,common,dict.fromkeys(flags.keys() & {XDTO_NAMESPACE_STATE,XDTO_PACKAGE_STATE}))
        return body,path,(),target,{},None,{}, {'Namespace':namespace},has_package
    template_type=None
    if kind in TEMPLATE_OWNERS:
        template_type=native_streams.TEMPLATE_TYPES.get(native.val(native_streams.template_content_field(kind,docs)))
        if template_type is None or flags.get(property_id) not in ('0','3'):
            return None
    elif property_id is not None and flags.get(property_id)!='3':
        return None
    dimensions=extension_task_addressing.native_projection(docs,key) if kind=='Task' else {}
    if child is not None and (child not in dimensions or dimensions[child][1] is None):
        return None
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
    feature_name=native.val(native_identity.common_identity(docs,feature)[2]) if feature!=native.ZERO else None
    if assignments:
        write_assignments(docs,key,kind,{},previous=assignments)
    omitted={state_ids[role] for role in roles}
    if template_type is not None:
        omitted.add(property_id)
    body=write_states(docs,common,dict.fromkeys(omitted))
    fields={} if template_type is None else {'TemplateType':template_type}
    return body,path,roles,target,assignments,feature_name,dimensions,fields,None


def extended_states(roles):
    return ''.join(f'<xr:PropertyState xmlns:xr="{xml_namespaces.READABLE}"><xr:Property>{role}</xr:Property>'
                   '<xr:State>Extended</xr:State></xr:PropertyState>\n\t\t'
                   for role in roles).encode('utf-8')


def restore_assignment_states(source,files,report):
    """Some exports retain the assigned child but omit its Extended marker."""
    rows={row['logical_key']:row for row in report['export']['storage']['entries']}
    pending={}
    for key,row in rows.items():
        outputs=row.get('outputs',())
        if row.get('disposition')!='supported' or len(outputs)!=1:
            continue
        path,=outputs
        if path.count('/')!=1 or not path.endswith('.xml'):
            continue
        kind=property_owner(path)
        fields=REFERENCE_TARGETS.get(kind,{})
        if not OWNED_REFERENCE_TARGETS.intersection(fields.values()) or path not in files:
            continue
        raw=files[path]
        if b'Adopted' not in raw:
            continue
        name=PurePosixPath(path).stem
        root,_,node=extension_data.declaration(raw,key,kind,name)
        if node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        record=dict(id=key,kind=kind,name=name,node=node)
        marked={entry.findtext(XR+'Property') for entry in node.findall(Q+'InternalInfo/'+XR+'PropertyState')}
        missing=[field for field,target in fields.items() if target in OWNED_REFERENCE_TARGETS
                 and field not in marked and declared_assignment(record,field=field)]
        if missing:
            pending[key]=path,raw,root,record,missing
    if not pending:
        return {}
    restored={}
    with extension_image.open_records(source,extension_image.read(source)) as records:
        for key,(path,raw,root,record,missing) in pending.items():
            node=record['node']
            internal=node.find(Q+'InternalInfo')
            state=native_state(records[key],key,record['name'])
            if (internal is None or state is None
                    or state[2]!=node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')):
                raise ValueError('Unverified adopted assignment owner: '+path)
            assignments=native_assignments(state[0],key,record['kind'],state[3])
            for field in missing:
                identity=assignments.get(field)
                if not identity or render_assignment(files,rows,record,field,identity,None)!=declared_assignment(record,field=field):
                    raise ValueError(f'Unverified adopted assignment {field}: {path}')
            start,end=xml_compare.element_spans(raw,root,{internal})[internal]
            restored[path]=insert_xml(raw,start,end,extended_states(missing),path)
    return restored


def restore_xml(files,rows,key,proof):
    _,path,roles,target,assignments,feature_name,dimensions,fields,has_package=proof
    row=rows[key]
    kind=property_owner(path)
    if row['disposition']!='supported' or row['outputs']!=[path]:
        raise ValueError('Projected CFE export omitted the adopted object: '+path)
    raw=files[path]
    root,_,node=extension_data.declaration(raw,key,kind,PurePosixPath(path).stem)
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
    additions={internal:extended_states(roles)} if roles else {}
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
    if has_package is not None:
        package=path[:-4]+'/Ext/Package.bin'
        stream=rows.get(key+'.0')
        if ((stream is not None)!=has_package or (package in files)!=has_package
                or has_package and (stream['disposition']!='supported' or stream['outputs']!=[package])):
            raise ValueError('Projected CFE export differs from the controlled XDTO package stream: '+path)
    for field,value in fields.items():
        if properties.find(Q+field) is not None:
            raise ValueError(f'Projected CFE export already contains {field}: {path}')
        additions[properties]=additions.get(properties,b'')+f'<{field}>{escape(value)}</{field}>'.encode('utf-8')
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
        folder=f'{metadata_structure.folder(record["kind"])}/{record["name"]}/{metadata_structure.folder(target_kind)}'
        prefix=f'{record["kind"]}.{record["name"]}.{target_kind}.'
    else:
        folder=metadata_structure.folder(target_kind)
        prefix=target_kind+'.'
    outputs=row.get('outputs',())
    if (row.get('disposition')!='supported' or len(outputs)!=1
            or PurePosixPath(outputs[0]).parent.as_posix()!=folder or outputs[0] not in files):
        raise ValueError(f'Projected CFE export omitted the assigned {target_kind}: {identity}')
    path,=outputs
    name=PurePosixPath(path).stem
    _,_,node=extension_data.declaration(files[path],identity,target_kind,name)
    if target_kind in OWNED_REFERENCE_TARGETS and (not valid_assignment_target(node,target_kind)
            or name not in {child.text for child in record['node'].findall(Q+'ChildObjects/'+Q+target_kind)}):
        raise ValueError(f'Projected CFE export changed the assigned own {target_kind}: {identity}')
    return prefix+name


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
    declarations=[extension_data.declaration(raw,key,kind,name) for raw in xml_bodies]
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
        projected_bodies.append(write_states(docs,common,dict.fromkeys(ids & (flags.keys() if kind in TEMPLATE_OWNERS else observed))))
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
        xml_namespaces.check_declarations(raw,'Unsafe extension XML declaration')
        root=ElementTree.fromstring(raw)
        node=root.find(Q+kind)
        if node is None or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
            continue
        entries=state_nodes(node,kind)
        key=native_identity.identifier(node.get('uuid'))
        assignments=xml_assignments(dict(kind=kind,id=key,node=node))
        dimensions={}
        if kind=='Task' and extension_task_addressing.xml_projection(node):
            if inventory is None:
                _,_,inventory,_=configuration_inventory.inventory(files.base,file_backed=True,files=files)
            dimensions=extension_task_addressing.resolved_dimensions(inventory[key],inventory)
        if not (entries or dimensions):
            continue
        if len(set(entries.values()))!=len(entries):
            raise ValueError('Duplicate adopted resource state: '+path)
        base=native_identity.identifier(node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject'))
        if key in states or key==base:
            raise ValueError('Invalid adopted object identity: '+path)
        fields=()
        if assignments:
            if inventory is None:
                _,_,inventory,_=configuration_inventory.inventory(files.base,file_backed=True,files=files)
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
    xml_namespaces.check_declarations(raw,'Unsafe extension XML declaration')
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
            render_body=native.matching_body_writer(raw,docs)
            assignments=native_assignments(docs,key,kind,flags)
            if assignments:
                write_assignments(docs,key,kind,{},previous=assignments)
            omitted={identity for identity in OWNER_STATES[kind].values() if flags.get(identity)=='3'}
            dimensions=extension_task_addressing.native_projection(docs,key) if kind=='Task' else {}
            if dimensions:
                extension_task_addressing.set_dimensions(docs,key,
                    {oid:(name,binding,None) for oid,(name,binding,_) in dimensions.items()})
            if omitted or dimensions:
                updates[key]=write_states(docs,common,dict.fromkeys(omitted),render_body=render_body)
                if kind in INHERITED_MODULE_OWNER_FIELDS:
                    name=native.val(common[2])
                    standalone_declarations.add(f'{metadata_structure.folder(kind)}/{name}.xml')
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
                common=native_identity.common_identity(docs,key,name)
                if native_identity.extension_registration_target(common) not in (None,native.ZERO):
                    raise ValueError('Compiled CFE changed the own Task binding: '+key)
                write_assignment_slots(docs,key,kind,assignments)
                updates[key]=native.text_bytes(docs)
                continue
            body=records[key]
            state=native_state(body,key,name)
            if state is None or state[2]!=base:
                raise ValueError('Compiled CFE changed the adoption binding: '+key)
            docs,common,_,flags=state
            render_body=native.matching_body_writer(body,docs)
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
            updates[key]=render_body(docs)
    return extension_image.install_records(candidate,image,target,updates)
