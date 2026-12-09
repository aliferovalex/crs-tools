"""Verify native dependencies of structured extension resources."""
import command_name_projection
import compiled_dependencies
import compiled_graph
import configuration_export
import extension_assignments
import extension_image
import external_dependencies
import metadata_identifiers
import metadata_type_references
import native_commands
import native_metadata as native
import native_object_profiles
import native_predefined_reader
import native_resource_references
import native_streams
import object_resources
from partial_command_interfaces import STANDARD_CODES, declared_inline_commands, standard_selector_codes
import platform_profiles
import role_name_projection
import role_rights_native
import xml_compare
import xml_metadata_references
import zero_subkonto_predefined as zero_accounts


TEMPLATE_TYPES={'DataCompositionSchema','DataCompositionAppearanceTemplate','GraphicalSchema'}
RESOURCE_CODECS={'CommonTemplate':'Template','Template':'Template','Role':'Rights','Style':'Style',
                 'Subsystem':'CommandInterface','CommonCommand':'CommandInterface',
                 'BusinessProcess':'Flowchart',
                 'ChartOfCalculationTypes':'Predefined'}


def verify_account_stream_retarget(original, compiled, old, new, oid, key, platform, replacements):
    prior=extension_assignments.verify(old[oid],old,original[oid],platform)
    target=extension_assignments.verify(new[oid],new,compiled[oid],platform)
    if zero_accounts.verify_limit_stream(original[key],compiled[key],original[oid],compiled[oid],oid,platform):
        return True
    if prior!=target and replacements.get(prior)!=target:
        return False
    suffix=native_predefined_reader.FAMILIES['ChartOfCharacteristicTypes'][1]
    if prior+suffix not in original or target+suffix not in compiled:
        return False
    before=native_predefined_reader.read(original[prior+suffix],'ChartOfCharacteristicTypes')
    after=native_predefined_reader.read(compiled[target+suffix],'ChartOfCharacteristicTypes')
    if before==after:
        return False
    translated={value:after[name] for name,value in before.items() if name in after}
    cells=native_predefined_reader.account_dimension_values(original[key])
    if any(value not in translated for values in cells.values() for value,_ in values):
        raise ValueError('New subkonto provider lacks a retained predefined name: '+oid)
    expected={row:tuple((translated[value],turnover) for value,turnover in values) for row,values in cells.items()}
    if expected!=native_predefined_reader.account_dimension_values(compiled[key]):
        raise ValueError('Subkonto values differ from their verified provider replacement: '+oid)
    return expected!=cells


def verify_predefined_changes(binding, source, candidate, image, before, after, streams, *,
                              platform=None, replacements=None, flowcharts=()):
    """Check retired values and prove stream changes derived from chart settings."""
    import predefined_rebinding

    retained=set(streams)&binding.image.records.keys()
    if not retained:
        if flowcharts:raise ValueError('Rebound flowchart has no retained predefined provider')
        return set()
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2]
             for files in (before,after))
    routes=object_resources.routes(new,codecs={'Predefined'})
    value_files={routes[key]['path']:after.get(routes[key]['path']) for key in retained&routes.keys()}
    if not value_files:
        if flowcharts:raise ValueError('Rebound flowchart has no changed predefined resource')
        return set()
    derived=set()
    with extension_image.open_records(source,binding.image) as original, extension_image.open_records(candidate,image) as final:
        proof=predefined_rebinding.proof(old,new,original,before,old,lambda _:original,value_files=value_files)
        if proof:
            created={oid:configuration_export.runtime_kind(new[oid],new) for oid in new.keys()-old.keys()}
            legacy=platform if platform is not None and platform_profiles.legacy(platform) else None
            predefined_rebinding.check_retained(proof,binding.documents(),final,removed=old.keys()-new.keys(),created=created,
                                               platform=legacy)
        if flowcharts:
            rules=object_resources.routes(new,codecs={'Flowchart'})
            for key in flowcharts:
                rule=rules.get(key)
                if (rule is None or rule['owner_id'] not in old
                        or not configuration_export.file_equal(rule['path'],before,after)):
                    raise ValueError('Rebound flowchart lacks its unchanged source XML: '+key)
            predefined_rebinding.verify_xml_resource_retargets(
                dict.fromkeys(flowcharts,'Flowchart'),proof,lambda keys:{key:original[key] for key in keys},final)
            derived.update(flowcharts)
        if platform is not None and platform_profiles.legacy(platform):
            calculation_replacements=predefined_rebinding.calculation_replacements(proof.get('changes',{}))
            for key in retained&routes.keys()&image.records.keys():
                route=routes[key]
                oid,path=route['owner_id'],route['path']
                if (oid not in old or oid not in binding.image.records or oid not in image.records
                        or not configuration_export.file_equal(path,before,after)):
                    continue
                if (new[oid]['kind']==zero_accounts.KIND
                        and verify_account_stream_retarget(original,final,old,new,oid,key,platform,replacements or {})):
                    derived.add(key)
                elif (new[oid]['kind']=='ChartOfCalculationTypes' and calculation_replacements
                      and predefined_rebinding.verify_calculation_stream_retarget(
                          original[key],final[key],oid,calculation_replacements)):
                    derived.add(key)
    return derived


def resource_route(kind):
    codec=RESOURCE_CODECS.get(kind)
    if codec is not None:
        return next(route for route in native_streams.routes(kind).values() if route['codec']==codec)


def export_path(record, files):
    q=configuration_export.Q
    kind=record['kind']
    route=resource_route(kind)
    if route is None or (route['codec']=='Template' and record['node'].findtext(q+'Properties/'+q+'TemplateType') not in TEMPLATE_TYPES):
        return None
    path=native_streams.export_path(record,route)
    if path not in files:
        return None
    if route['codec']!='Flowchart' and record['node'].findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own'):
        label={'CommonCommand':'common command','Subsystem':'subsystem','Role':'role','Style':'style',
               'ChartOfCalculationTypes':'calculation chart'}.get(kind,'template')
        raise ValueError(f'Extension resource requires an own {label} declaration: {record["id"]}')
    return path


def command_interface_owners(index,stream):
    links,commands=native_resource_references.command_interface_slots(stream)
    owners=set()
    for kind,values in links.items():
        for value in values:
            if index.inventory.get(value,{}).get('kind')!=kind:
                raise ValueError('Unresolved extension command interface '+kind+' reference: '+value)
            index.facts(value)
            owners.add(value)
    for code,value in commands:
        owner=compiled_dependencies.identity_owner(index,value)
        if owner not in index.inventory:
            raise ValueError('Unresolved extension command selector: '+value)
        index.facts(owner)
        record=index.inventory[owner]
        kind=record['kind']
        if owner==value:
            codes={0} if kind=='CommonCommand' else {
                item for action in STANDARD_CODES.get(kind,{}) for item in standard_selector_codes(kind,action)}
            valid=code in codes
        else:
            declared=declared_inline_commands(record).get(value)
            layout=native_object_profiles.layout(kind,index.platform)
            body=native.Parser(index.image[owner].decode('utf-8-sig')).documents()
            valid=(code==0 and declared is not None and native_commands.names(body[0],layout).get(value)==declared)
        if not valid:
            raise ValueError(f'Unknown extension command interface selector: {code}:{value}')
        owners.add(owner)
    return owners


def verify(index,record,body,stream,xml):
    oid,kind=record['id'],record['kind']
    if kind in ('Subsystem','CommonCommand'):
        return command_interface_owners(index,stream)-{oid}
    route=resource_route(kind)
    seen=external_dependencies.stream_references(kind,oid,body,{oid+route['suffix']:stream},native_streams.assets(index))
    owners={compiled_dependencies.identity_owner(index,key) for key in seen}
    if route['codec']=='Predefined':
        if seen!=owners or any(index.inventory.get(plan,{}).get('kind')!=kind for plan in owners):
            raise ValueError('Unresolved extension predefined calculation plan: '+oid)
        for plan in owners:
            index.facts(plan)
        return owners-{oid}
    if kind=='Role':
        if None in owners or not owners<=index.inventory.keys():
            raise ValueError('Unresolved extension role reference: '+record['id'])
        for owner in owners:
            index.facts(owner)
        return owners-{record['id']}
    keys=metadata_type_references.required(xml,index)
    declared=set(index.resolve_required(keys).values())
    references,_=xml_metadata_references.read(xml)
    declared.update(named_references(index,references))
    if kind=='Style' and seen!=declared:
        raise ValueError('Compiled extension style differs from its declared reference UUIDs: '+oid)
    if not declared<=seen:
        raise ValueError('Compiled extension resource is missing declared reference UUIDs: '+record['id'])
    owners-={None,record['id']}
    if not owners<=index.inventory.keys():
        raise ValueError('Extension resource relations refer outside the verified repository: '+record['id'])
    return owners


def named_references(index,references):
    identities=set()
    for path,kind in references:
        if kind=='NativeStyleItemReference':
            if index.inventory.get(path,{}).get('kind')!='StyleItem':
                raise ValueError('Unresolved extension template style reference: '+path)
            identities.add(path)
        elif kind in ('OptionalStyleItemReference','PictureReference') or (
                kind=='MDObjectRef' and path.startswith(('BusinessProcess.','StyleItem.'))):
            target,_,name=path.partition('.')
            matches=[oid for oid,row in index.inventory.items() if (row['kind'],row['name'])==(target,name)]
            if not matches and kind=='OptionalStyleItemReference':
                continue  # Platform style names do not refer to a stored StyleItem.
            if len(matches)!=1:
                raise ValueError('Unresolved or ambiguous extension template reference: '+path)
            identities.add(matches[0])
    for oid in identities:
        index.facts(oid)
    return identities


def is_owned_command_interface(path):
    return path.startswith(('Subsystems/','CommonCommands/')) and path.endswith('/Ext/CommandInterface.xml')


def projected_selector_paths(binding,source,image,before,after,changed,platform):
    paths={path for path in before.keys() & after.keys()
           if path.endswith(('/Ext/Rights.xml','/Ext/CommandInterface.xml','/Ext/Form.xml'))
           and not configuration_export.file_equal(path,before,after)}
    if not paths or not any('.' not in key for key in changed):
        return []
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2] for files in (before,after))
    codecs={'Rights','CommandInterface','ManagedForm'}
    old_routes=object_resources.routes(old,codecs=codecs)
    verified=[]
    with extension_image.open_records(source,binding.image) as original:
        names=role_name_projection.Names(old,new,set(changed),original.__getitem__,platform)
        if not names.renamed:
            return []
        for key,route in object_resources.routes(new,codecs=codecs).items():
            path=route['path']
            if (path not in paths or old_routes.get(key)!=route or key not in binding.image.records
                    or binding.image.records[key]!=image.records.get(key)):
                continue
            if route['codec']=='Rights':
                native_ids=role_name_projection.renamed_native_links(names,original[key])
                if native_ids is None:
                    continue
                projected,_=role_name_projection.project_file(names,native_ids,before[path],after[path],path,path)
            else:
                projected,_=command_name_projection.project_file(names,before[path],after[path],path,path,lambda:original[key])
            if xml_compare.file_equal(path,projected,after[path]):
                verified.append(path)
    return sorted(verified)


def verify_reference_substitution(role, stream, before, after, replacements):
    original,compiled=(native.Parser(raw.decode('utf-8-sig')).documents() for raw in (before,after))
    if role=='rights':
        reference_atoms=role_rights_native.reference_atoms
    elif role=='command-interface':
        reference_atoms=native_resource_references.command_interface_reference_atoms
    else:
        raise ValueError('Unsupported extension resource substitution: '+role)
    for atom in reference_atoms(original):
        oid=native.val(atom)
        atom.value=replacements.get(oid,oid)
    if role=='rights':
        original,compiled=map(role_rights_native.order_file_objects,(original,compiled))
    if native.text_bytes(original)!=native.text_bytes(compiled):
        raise ValueError('Extension resource differs beyond its verified UUID substitutions: '+stream)


def prepare(binding,source,candidate,image,before,after,changed,outputs,platform,*,objects=None,object_records=(),
            replacements=None,verified_predefined=(),verified_flowcharts=()):
    from partial_resource_files import resource_retarget_proof, verify_reference_retargets

    classes={metadata_identifiers.class_id(kind) for kind,codec in RESOURCE_CODECS.items()
             if codec not in ('CommandInterface','Predefined','Flowchart')}
    interfaces={key for key,paths in outputs.items()
                if key not in object_records and any(is_owned_command_interface(path) for path in paths)}
    calculation_class=metadata_identifiers.class_id('ChartOfCalculationTypes')
    suffix=resource_route('ChartOfCalculationTypes')['suffix']
    calculations={key for key in verified_predefined if key not in object_records and key.endswith(suffix)
                  and binding.records.get(key[:-len(suffix)],{}).get('class_id')==calculation_class}
    flowcharts=set(verified_flowcharts)-set(object_records)
    attached_streams=interfaces|calculations|flowcharts
    candidates={key for key in changed if key.endswith('.0') and binding.records[key]['class_id'] in classes}|attached_streams
    if not candidates:
        return {},set(),{},objects
    relations={}
    retargeted={}
    with extension_image.open_records(source,binding.image) as original, extension_image.open_records(candidate,image) as compiled:
        inventories=None
        for stream in sorted(candidates):
            attached=stream in attached_streams
            oid=binding.owners.get(stream.partition('.')[0]) if attached else binding.records[stream]['object_id']
            kind=metadata_identifiers.class_labels().get(binding.records.get(oid,{}).get('class_id'))
            route_info=resource_route(kind)
            label={'CommonCommand':'common command','Subsystem':'subsystem','Role':'role','Style':'style',
                   'BusinessProcess':'flowchart',
                   'ChartOfCalculationTypes':'calculation predefined data'}.get(kind,'template')
            if (not oid or route_info is None or attached!=(route_info['codec'] in ('CommandInterface','Predefined','Flowchart'))
                    or stream!=oid+route_info['suffix'] or oid not in original or oid not in compiled):
                raise ValueError(f'Extension {label} stream differs from archive owner: {stream}')
            if stream in calculations:
                old_plans,new_plans=(native_predefined_reader.calculation_references(records[stream])-{oid}
                                     if stream in records else set() for records in (original,compiled))
                if old_plans==new_plans:
                    continue
            old_body,new_body=original[oid],compiled[oid]
            if route_info['codec']=='Template':
                types={native_streams.TEMPLATE_TYPES.get(native_streams.template_content_code(kind,body)) for body in (old_body,new_body)}
                if not types&TEMPLATE_TYPES:
                    continue
                if len(types)!=1:
                    raise ValueError('Extension template representation changed: '+oid)
            if inventories is None:
                inventories=[configuration_export.inventory(files.base,file_backed=True,files=files)[2]
                             for files in (before,after)]
                old_index,new_index=(compiled_graph.TypeIndex(inventory,records,platform,include_extension=True)
                                     for inventory,records in zip(inventories,(original,compiled)))
                named_replacements={}
                for retired,introduced in (replacements or {}).items():
                    name=old_index.metadata_path(retired)
                    if name==new_index.metadata_path(introduced):
                        named_replacements[retired]=(introduced,name)
                request=dict(_source_types=old_index,_compiled_types=new_index)
                objects=objects if objects is not None else binding.documents()
            old,new=(inventory[oid] for inventory in inventories)
            old_path,new_path=export_path(old,before),export_path(new,after)
            path=old_path or new_path
            route=object_resources.routes({oid:new},codecs={route_info['codec']}).get(stream)
            paths=outputs[stream]
            if (not path or any(native_streams.export_path(record,route_info)!=path for record in (old,new))
                    or (old_path is not None,new_path is not None)!=(stream in original,stream in compiled)
                    or path not in paths
                    or not all(object_resources.matches(route,file) for file in paths)
                    or attached and stream not in flowcharts and paths!=[path]):
                raise ValueError(f'Extension {label} paths differ from verified export: {oid}')
            descriptor=objects[oid][0]
            identity=tuple(native.val(descriptor[field]) for field in (2,3,9))
            for index in (old_index,new_index):
                facts=index.facts(oid)
                if (facts.class_id,facts.parent_id,facts.name)!=identity:
                    raise ValueError(f'Extension {label} identity differs from archive descriptor: {oid}')
            previous=native.metadata_relations(descriptor[14])
            old_raw,new_raw=original.get(stream),compiled.get(stream)
            source_owners=verify(old_index,old,old_body,old_raw,before[path].decode('utf-8-sig')) if old_raw is not None else set()
            if not source_owners<=previous.keys():
                raise ValueError(f'Extension {label} source relations differ from its verified stream: {oid}')
            if new_raw is not None:
                verify(new_index,new,new_body,new_raw,after[path].decode('utf-8-sig'))
            role=native_streams.route_role(route_info)
            if (named_replacements and role in ('rights','command-interface','style') and old_raw is not None
                    and new_raw is not None and all(configuration_export.file_equal(file,before,after) for file in paths)):
                proof=resource_retarget_proof(role,path,before[path],named_replacements,lambda:old_raw)
                if proof:
                    pairs=proof['references']
                    if role=='style':
                        verify_reference_retargets({stream:proof},{stream:old_raw},{stream:new_raw})
                    else:
                        verify_reference_substitution(role,stream,old_raw,new_raw,pairs)
                    retargeted[stream]=pairs
            change=dict(object_id=oid,object_xml=configuration_export.object_xml(new))
            relations[oid]=compiled_dependencies.reconcile(request,change,new_body,
                {stream:new_raw} if new_raw is not None else {},previous,
                old_body,{stream:old_raw} if old_raw is not None else {})
    return relations,interfaces,retargeted,objects
