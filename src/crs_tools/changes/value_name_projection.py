"""Project verified design-time value names from CF, CFE and pinned snapshots."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.changes import metadata_targets
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_predefined_reader
from crs_tools.metadata import native_asset_owners
from crs_tools.changes import predefined_rebinding
from crs_tools.changes import type_name_projection


PREDEFINED_PATH='/Ext/Predefined.xml'
OWNERSHIP=MD+'Properties/'+MD+'ObjectBelonging'
CALCULATION='ChartOfCalculationTypes'
ACCOUNT='ChartOfAccounts'
CHARACTERISTIC='ChartOfCharacteristicTypes'
PREDEFINED_CONSUMERS={CALCULATION:CALCULATION,ACCOUNT:CHARACTERISTIC}
RESOURCE_OWNERS=frozenset({'BusinessProcess',*PREDEFINED_CONSUMERS})
RESOURCE_CODECS=frozenset(predefined_rebinding.XML_RESOURCE_FIELDS)|{'Predefined'}


def enum_declaration_path(path):
    directory,_,name=path.replace('\\','/').rpartition('/')
    return directory=='Enums' and name.endswith('.xml')


def provider_path(path):
    return enum_declaration_path(path) or path.replace('\\','/').endswith(PREDEFINED_PATH)


def enum_names(record):
    return {f'Enum.{record["name"]}.EnumValue.{name}':oid
            for oid,name in metadata_references.enum_values(record['node'])}


def same_scope(previous,current):
    return (previous['parent_id'],previous['kind'])==(current['parent_id'],current['kind'])


def own_scope(previous,current):
    return same_scope(previous,current) and all(
        row['node'].findtext(OWNERSHIP) in (None,'Own') for row in (previous,current))


def retained_names(previous,current,owner,occupied):
    lookup={value:name for name,value in current.items()}
    return {name:lookup[value] for name,value in previous.items() if value in lookup and lookup[value]!=name
            and occupied.get(name.casefold(),(owner,value))==(owner,value)}


def reference_alias(record):
    return f'cfg:{record["kind"]}Ref.{record["name"]}'


def retained_type(previous,current):
    old,new=(compiled_graph.generated_type_aliases(row).get(reference_alias(row)) for row in (previous,current))
    return old if old==new else None


def stable_enum_names(old,new,read):
    current={oid:row for oid,row in new.items() if row['kind']=='Enum'}
    enums={oid:enum_names(row) for oid,row in current.items() if 'node' in row}
    labels={row['name'].casefold():oid for oid,row in current.items()}
    occupied={name.casefold():(oid,value) for oid,names in enums.items() for name,value in names.items()}
    renamed={}
    for oid in old.keys() & enums.keys():
        prior,final=old[oid],new[oid]
        if (prior['kind']!='Enum' or labels.get(prior['name'].casefold(),oid)!=oid
                or not own_scope(prior,final)):
            continue
        previous=enum_names(prior)
        changes=retained_names(previous,enums[oid],oid,occupied)
        if not changes:
            continue
        type_id=retained_type(prior,final)
        if type_id is None:
            continue
        identity=metadata_targets.Target(oid,metadata_identifiers.class_id('Enum'),prior['parent_id'],native.ZERO,prior['name'])
        proven={}
        try:
            body,=native.Parser(read(oid).decode('utf-8-sig')).documents()
            metadata_references.add_enum_identity(proven,body,identity,set(previous.values()))
        except (ValueError,TypeError,IndexError,AttributeError,KeyError):
            continue
        for former,current_name in changes.items():
            if proven.get(former)==(type_id,previous[former]):
                metadata_references.reference_name(current_name)
                renamed[former]=current_name,proven[former]
    return renamed


def predefined_names(label,values):
    return {label+'.'+name:value for name,value in values.values()}


def stable_predefined_names(old,new,original,target,read,platform):
    families=native_predefined_reader.FAMILIES
    owners={oid:row for oid,row in new.items() if row['kind'] in families}
    labels={(row['kind'],row['name'].casefold()):oid for oid,row in owners.items()}
    renamed={}
    for oid in old.keys() & owners.keys():
        prior,final=old[oid],new[oid]
        kind=prior['kind']
        if (kind not in families or 'node' not in final or not own_scope(prior,final)
                or labels.get((kind,prior['name'].casefold()),oid)!=oid):
            continue
        old_path,path=(row['path'][:-4]+PREDEFINED_PATH for row in (prior,final))
        if old_path not in original or path not in target:
            continue
        before,after=original[old_path],target[path]
        if before==after and prior['name']==final['name']:
            continue
        source_values=predefined_rebinding.xml_values(before)
        previous=predefined_names(kind+'.'+prior['name'],source_values)
        current=predefined_names(kind+'.'+final['name'],predefined_rebinding.xml_values(after))
        changes=retained_names(previous,current,oid,{name.casefold():(oid,value) for name,value in current.items()})
        if not changes or (type_id:=retained_type(prior,final)) is None:
            continue
        try:
            if (native_predefined_reader.read(read(oid+families[kind][1]),kind)!=dict(source_values.values())
                    or type_name_projection.native_binding(prior,reference_alias(prior),platform,read(oid))!=type_id):
                continue
        except (ValueError,TypeError,IndexError,AttributeError,KeyError):
            continue
        for former,current_name in changes.items():
            metadata_references.reference_name(current_name)
            renamed[former]=current_name,(type_id,previous[former])
    return renamed


def project_file(renamed,markers,previous,current,read,*,codec=None,owner=None,kind=None,provider=None):
    if not renamed or not any(marker in previous for marker in markers):
        return previous,current
    if codec=='Predefined':
        if kind==ACCOUNT:
            return project_subkonto_links(previous,current,read,provider,renamed)
        return project_calculation_links(previous,current,read,owner,renamed)

    def pairs():
        raw=read()
        if codec:
            return metadata_references.resource_value_pairs(codec,raw)
        return metadata_references.native_value_pairs(native.Parser(raw.decode('utf-8-sig')).documents())

    return metadata_references.project_names(previous,current,renamed,pairs)


def calculation_sites(root,_):
    q=predefined_rebinding.Q
    for item in root.iter(q+'Item'):
        for _,section,_ in native_predefined_reader.CALCULATION_TABLES:
            for node in item.findall(f'{q}{section}/{q}CalculationType'):
                if not node.attrib and not len(node):
                    yield node,(item.get('id'),section,node.text)


def project_calculation_links(previous,current,read,owner,renamed):
    def resolve(sites):
        if not any(reference in renamed for _,_,reference in sites):
            return {}
        pairs={(item,section,link) for item,_,tables in native_predefined_reader.calculation_items(read(),owner)
               for section,(_,links) in tables.items() for link in links}
        return {site:renamed[site[2]][0] for site in sites
                if site[2] in renamed and (site[0],site[1],renamed[site[2]][1]) in pairs}

    return metadata_references.project_matching_names(previous,current,calculation_sites,resolve)


def account_sites(root,_):
    q=predefined_rebinding.Q
    for item in root.iter(q+'Item'):
        for node in item.findall(f'{q}ExtDimensionTypes/{q}ExtDimensionType'):
            if set(node.attrib)=={'name'}:
                yield node,(item.get('id'),node.get('name'))


def project_subkonto_links(previous,current,read,provider,renamed):
    def resolve(sites):
        matching={site for site in sites if site[1] in renamed}
        if not matching or (owner:=provider()) is None:
            return {}
        values={oid:{value for value,_ in dimensions}
                for (_,oid,_),dimensions in native_predefined_reader.account_dimension_values(read()).items()}
        return {(account,ref):renamed[ref][0] for account,ref in matching
                if renamed[ref][1][0]==owner and renamed[ref][1][1] in values.get(account,())}

    return metadata_references.project_matching_names(previous,current,account_sites,resolve,attribute='name')


def predefined_redirects(renamed,records):
    kinds=PREDEFINED_CONSUMERS.values()
    owners={(row['kind'],row['name']):oid for oid,row in records.items() if row['kind'] in kinds}
    result={kind:{} for kind in kinds}
    for reference,(name,(_,value)) in renamed.items():
        kind,provider,_,_=metadata_references.reference_name(reference)
        if (kind,provider) in owners:
            result[kind][reference]=name,(owners[kind,provider],value)
    return result


def retained_subkonto_provider(owner,read,platform,previous,current,old,new):
    from crs_tools.compiler.export_xml import declared_assignment

    provider=native_predefined_reader.account_dimension_owner(read(owner),owner,platform)
    if provider is None or provider not in old or provider not in new:
        return None
    for declaration,target in ((previous,old[provider]),(current,new[provider])):
        if (target['kind']!=CHARACTERISTIC or target['parent_id']!=declaration['parent_id']
                or declared_assignment(declaration)!=CHARACTERISTIC+'.'+target['name']):
            return None
    return provider


def project_complete(records,bindings,old,new,original,target,platform,*,comparison_at_target=False):
    renamed=stable_enum_names(old,new,records.__getitem__)
    renamed.update(stable_predefined_names(old,new,original,target,records.__getitem__,platform))
    if not renamed:
        return {},{}
    markers=tuple(name.encode('utf-8') for name in renamed)
    comparison,files={},{}
    predefined=predefined_redirects(renamed,old)

    def project(key,old_path,path,*,codec=None,owner=None):
        if path not in target or old_path not in original:
            return
        previous,current=original[old_path],target[path]
        kind=old[owner]['kind'] if owner is not None else None
        names=predefined.get(PREDEFINED_CONSUMERS.get(kind),{}) if codec=='Predefined' else renamed
        before,after=project_file(names,markers,previous,current,lambda:records[key],codec=codec,owner=owner,kind=kind,
            provider=lambda:retained_subkonto_provider(owner,records.__getitem__,platform,old[owner],new[owner],old,new))
        if before!=previous:
            comparison[path if comparison_at_target else old_path]=before
        if after!=current:
            files[path]=after

    for oid in old.keys() & new.keys() & records.keys():
        if same_scope(old[oid],new[oid]):
            project(oid,old[oid]['path'],new[oid]['path'])
    if bindings:
        previous_routes=native_asset_owners.routes(old,codecs=RESOURCE_CODECS)
        for key,route in native_asset_owners.routes(new,codecs=RESOURCE_CODECS).items():
            prior=previous_routes.get(key)
            if (prior is not None and (prior['owner_id'],prior['codec'])==(route['owner_id'],route['codec']) and key in records
                    and bindings.get(prior['path'])==key
                    and same_scope(old[prior['owner_id']],new[route['owner_id']])):
                project(key,prior['path'],route['path'],codec=route['codec'],owner=route['owner_id'])
    return comparison,files


def covered_resources(data,records):
    from crs_tools.changes import native_owner_paths

    routes={key:(owner,path,'ManagedForm') for key,(owner,path) in native_owner_paths.form_layouts(data).items()}
    owners={oid:record for oid,record in records.items() if record['kind'] in RESOURCE_OWNERS}
    for key,route in native_asset_owners.routes(owners,codecs={'Flowchart','Predefined'}).items():
        entry=data['entries'].get(key,{})
        if entry.get('owner_id')==route['owner_id'] and route['path'] in entry.get('outputs',()):
            routes[key]=route['owner_id'],route['path'],route['codec']
    return routes


def project_covered(data,target,frozen,expected,originals,read,platform):
    if not any(provider_path(path) for path in expected):
        return {}
    from crs_tools.compiler.export_xml import metadata_xml
    from crs_tools.changes import role_name_projection
    previous=role_name_projection.partial_records(data)
    final=role_name_projection.partial_records(target)
    files=data['files']
    declarations={}
    providers,predefined={},{}
    for oid in previous.keys() & final.keys():
        old,new=previous[oid],final[oid]
        old_path,path=old.get('path'),new.get('path')
        if (old_path not in files or files[old_path]['owner_ids']!=[oid]
                or data['entries'].get(oid,{}).get('outputs')!=[old_path]
                or not same_scope(old,new)):
            continue
        if path in originals:
            declarations[path]=oid,old_path
        resource=path[:-4]+PREDEFINED_PATH
        predefined_provider=new['kind'] in native_predefined_reader.FAMILIES and resource in expected
        if (new['kind']=='Enum' and path in expected) or predefined_provider:
            original_raw=frozen_bytes(frozen,old_path,files[old_path])
            providers[oid]=dict(old,node=metadata_xml(original_raw,oid))
            final[oid]=dict(new,node=metadata_xml(expected.get(path,original_raw),oid))
        if predefined_provider:
            old_resource=old_path[:-4]+PREDEFINED_PATH
            entry=data['entries'].get(oid+native_predefined_reader.FAMILIES[old['kind']][1],{})
            if (entry.get('outputs')==[old_resource] and old_resource in files
                    and files[old_resource]['owner_ids']==[oid]):
                predefined[old_resource]=frozen_bytes(frozen,old_resource,files[old_resource])

    renamed=stable_enum_names(providers,final,read)
    renamed.update(stable_predefined_names(providers,final,predefined,expected,read,platform))
    if not renamed:
        return {}
    markers=tuple(name.encode('utf-8') for name in renamed)
    redirects=predefined_redirects(renamed,previous)
    updates={}

    def subkonto_provider(owner):
        prior,next_record=previous[owner],final[owner]
        path=prior['path']
        if path not in files or files[path]['owner_ids']!=[owner]:
            return None
        raw=frozen_bytes(frozen,path,files[path])
        old_record=dict(prior,id=owner,node=metadata_xml(raw,owner))
        next_record=dict(next_record,id=owner,node=metadata_xml(expected.get(next_record['path'],raw),owner))
        return retained_subkonto_provider(owner,read,platform,old_record,next_record,previous,final)

    def project(key,old_path,path,*,codec=None,owner=None):
        previous_raw=frozen_bytes(frozen,old_path,files[old_path])
        current=originals[path]
        kind=previous[owner]['kind'] if owner is not None else None
        names=redirects.get(PREDEFINED_CONSUMERS.get(kind),{}) if codec=='Predefined' else renamed
        _,effective=project_file(names,markers,previous_raw,current,lambda:read(key),codec=codec,owner=owner,kind=kind,
                                 provider=lambda:subkonto_provider(owner))
        if effective!=current:
            updates[path]=effective

    for path,(oid,old_path) in declarations.items():
        project(oid,old_path,path)
    if any(path.endswith(('/Ext/Form.xml','/Ext/Flowchart.xml',PREDEFINED_PATH)) for path in originals):
        old_resources=covered_resources(data,previous)
        for key,(owner,path,codec) in covered_resources(target,final).items():
            prior=old_resources.get(key)
            if (prior is not None and prior[0]==owner and path in originals and prior[1] in files
                    and prior[2]==codec
                    and files[prior[1]]['owner_ids']==[owner] and owner in previous and owner in final
                    and same_scope(previous[owner],final[owner])):
                project(key,prior[1],path,codec=codec,owner=owner)
    return updates
