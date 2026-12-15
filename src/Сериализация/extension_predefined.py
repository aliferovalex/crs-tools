"""Compile complete predefined data for own extension objects in a regular CF."""
from copy import deepcopy
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import calculation_base_plans
import calculation_link_retention
import calculation_predefined_export
import compiled_graph
import compiler_type_context
import configuration_export
import export_coverage
import export_snapshot
import extension_assignments
import extension_image
import cf_records, ibcmd_backend
import metadata_references
import native_collections
import native_metadata as native
import native_object_profiles
import native_predefined_reader
import object_resources
import predefined_rebinding
import xml_compare
import xml_metadata_references
import xml_namespaces
import zero_subkonto_predefined as zero_accounts


PROPERTIES=('CodeType','CodeLength','CodeAllowedLength','DescriptionLength','Hierarchical','HierarchyType')
CHARACTERISTIC='ChartOfCharacteristicTypes'
ACCOUNT='ChartOfAccounts'
CALCULATION=calculation_link_retention.KIND
CHART_FIELDS={CHARACTERISTIC:('Type',),ACCOUNT:('OrderLength','ExtDimensionTypes','MaxExtDimensionCount'),
              CALCULATION:('DependenceOnCalculationTypes','BaseCalculationTypes','ActionPeriodUse')}
Q=configuration_export.Q
Q_PROPS=Q+'Properties'


def provider_identity(files, reference):
    if not reference:
        return native.ZERO,None
    kind,_,name=reference.partition('.')
    if kind!=CHARACTERISTIC or not name.isidentifier():
        raise ValueError('Invalid subkonto provider: '+reference)
    path=f'{configuration_export.folder(kind)}/{name}.xml'
    if path not in files:
        return None,path
    root=ET.fromstring(files[path])
    oid=compiled_graph.identifier(root[0].get('uuid','')) if len(root)==1 else ''
    export_coverage.declaration_node(root,oid,kind,name)
    return oid,path


def account_settings_updates(original, target, records, platform):
    """Project a verified assignment or a zero-limit transition in a retained chart."""
    bodies,resources,pending={},set(),{}
    profile=native_object_profiles.layout(ACCOUNT,platform)['scalar_properties']['MaxExtDimensionCount']['integer']
    for path in sorted(original.keys()&target.keys()):
        if (not path.startswith(zero_accounts.FOLDER+'/') or path.count('/')!=1 or not path.endswith('.xml')
                or configuration_export.file_equal(path,original,target)):
            continue
        before,after=(ET.fromstring(files[path]) for files in (original,target))
        if len(before)!=1 or len(after)!=1:
            continue
        oid=before[0].get('uuid','')
        if (oid!=after[0].get('uuid') or oid not in records or any(
                node.findtext(Q_PROPS+'/'+Q+'ObjectBelonging') not in (None,'Own') for node in (before[0],after[0]))):
            continue
        chart=Path(path).stem
        nodes=[export_coverage.declaration_node(root,oid,ACCOUNT,chart) for root in (before,after)]
        crossing=zero_accounts.declared_zero_limit(nodes[0])!=zero_accounts.declared_zero_limit(nodes[1])
        references=[extension_assignments.declared(dict(id=oid,kind=ACCOUNT,node=node)) for node in nodes]
        if not crossing and references[0]==references[1]:
            continue
        (prior,prior_path),(provider_id,_)=tuple(provider_identity(files,reference)
            for files,reference in zip((original,target),references))
        if prior is None or provider_id is None or (prior!=native.ZERO and prior not in records):
            continue
        limits=[]
        for node in nodes:
            fields=node.findall(zero_accounts.LIMIT_FIELD)
            if len(fields)!=1 or len(fields[0]) or fields[0].attrib:
                raise ValueError('Invalid predefined chart subkonto limit: '+path)
            limit=native_predefined_reader.number(native.atom((fields[0].text or '').strip()))
            if not profile['min']<=limit<=profile['max']:
                raise ValueError('Predefined chart subkonto limit is out of range: '+path)
            limits.append(limit)
        if any(limit and provider==native.ZERO for limit,provider in zip(limits,(prior,provider_id))):
            raise ValueError('Active subkonto requires a registered characteristic types chart: '+path)
        raw=records[oid]
        name,limit,provider=native_predefined_reader.account_dimension_fields(raw,oid,platform)
        if name!=chart or native_predefined_reader.number(limit)!=limits[0] or native.val(provider)!=prior:
            raise ValueError('Source chart differs from its native subkonto settings: '+path)
        if provider_id!=native.ZERO and provider_id not in records:
            pending[path]=prior_path,provider_id
            continue
        edits=[(slot.start,slot.start+len(native.val(slot)),value)
               for slot,value in ((limit,str(limits[1])),(provider,provider_id)) if native.val(slot)!=value]
        if edits:
            bodies[oid]=native_collections.splice(raw,raw.decode('utf-8-sig'),edits)
        if crossing:
            resources.add(path[:-4]+'/Ext/Predefined.xml')
    return bodies,resources,pending


def project_account_providers(original, target, pending):
    """Restore affected account subtrees until newly declared providers exist."""
    providers={path for path,_ in pending.values() if path is not None}
    retired=providers-target.keys()
    restored=set(pending)|providers
    prefixes=tuple(path[:-4]+'/' for path in restored)
    projected=target.select(name for name in target if name not in restored and not name.startswith(prefixes))
    for name in original:
        if name in restored or name.startswith(prefixes):
            projected[name]=original[name]
    if retired:
        path='Configuration.xml'
        root=ET.fromstring(target[path])
        children=root[0].find(Q+'ChildObjects')
        prior=ET.fromstring(original[path])[0].find(Q+'ChildObjects')
        names={Path(declaration).stem for declaration in retired}
        prior_providers=prior.findall(Q+CHARACTERISTIC)
        if any(sum(item.text==name for item in prior_providers)!=1 for name in names):
            raise ValueError('Invalid registration of a retired subkonto provider')
        preceding=set()
        for item in prior_providers:
            if item.text in names:
                positions={row.text:index for index,row in enumerate(children) if row.tag==Q+CHARACTERISTIC}
                if item.text in positions:
                    raise ValueError('Retired subkonto provider is already registered: '+item.text)
                anchors=[positions[name] for name in preceding&positions.keys()]
                position=max(anchors)+1 if anchors else min(positions.values(),default=len(children))
                children.insert(position,deepcopy(item))
            preceding.add(item.text)
        projected[path]=configuration_export.replace_root_registrations(target[path],[(row.tag,row.text) for row in children])
    return projected


def rebound_account_resources(original, target, records, platform):
    """Choose unchanged account XML whose retained provider reassigns a value name."""
    folder=configuration_export.folder(CHARACTERISTIC)+'/'
    ending='/Ext/Predefined.xml'
    provider_suffix=native_predefined_reader.FAMILIES[CHARACTERISTIC][1]
    revisions={}
    for path in original:
        if (not path.startswith(folder) or not path.endswith(ending)
                or configuration_export.file_equal(path,original,target)):
            continue
        name=path[len(folder):-len(ending)]
        if not name.isidentifier():
            continue
        reference=CHARACTERISTIC+'.'+name
        prior,_=provider_identity(original,reference)
        current,_=provider_identity(target,reference)
        key=prior+provider_suffix if prior is not None else None
        if prior!=current or key not in records:
            continue
        values=native_predefined_reader.read(records[key],CHARACTERISTIC)
        requested=predefined_rebinding.xml_values(target[path]) if path in target else {}
        edits=predefined_rebinding.value_changes(values,requested)
        if edits:
            revisions[prior]={source:replacement for source,replacement,_ in edits.values()}
    if not revisions:
        return set()

    paths=set()
    for path in original:
        if (not path.startswith(zero_accounts.FOLDER+'/') or not path.endswith(ending)
                or not configuration_export.file_equal(path,original,target)):
            continue
        declaration=path[:-len(ending)]+'.xml'
        if declaration not in original or declaration not in target:
            continue
        left,right=(ET.fromstring(files[declaration]) for files in (original,target))
        if len(left)!=1 or len(right)!=1:
            continue
        owner=left[0].get('uuid','')
        stream=owner+zero_accounts.SUFFIX
        if (owner!=right[0].get('uuid') or owner not in records or stream not in records
                or any(doc[0].findtext(Q_PROPS+'/'+Q+'ObjectBelonging') not in (None,'Own') for doc in (left,right))):
            continue
        prior,current=(extension_assignments.declared(dict(id=owner,kind=ACCOUNT,node=doc[0])) for doc in (left,right))
        if prior!=current:
            continue
        provider=native_predefined_reader.account_dimension_owner(records[owner],owner,platform)
        if provider not in revisions:
            continue
        old_provider,_=provider_identity(original,prior)
        if old_provider!=provider:
            raise ValueError('Declared subkonto provider differs from its native UUID: '+declaration)
        cells=native_predefined_reader.account_dimension_values(records[stream])
        affected={identity for values in cells.values() for identity,_ in values}&revisions[provider].keys()
        if any(revisions[provider][identity] is None for identity in affected):
            raise ValueError('Predefined account retains a deleted subkonto name: '+path)
        if affected:
            paths.add(path)
    return paths


def rebound_calculation_resources(original, target, records):
    """Include unchanged resources linked to replaced calculation item UUIDs."""
    folder=configuration_export.folder(CALCULATION)+'/'
    ending='/Ext/Predefined.xml'
    changed={path for path in original if path.startswith(folder) and path.endswith(ending)
             and not configuration_export.file_equal(path,original,target)}
    if not changed:
        return set()

    def own_plans(files):
        declarations={path:files[path] for path in files if path.startswith(folder)
                      and path.count('/')==1 and path.endswith('.xml')}
        if any(b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper() for raw in declarations.values()):
            raise ValueError('Unsafe extension calculation declaration')
        return {oid:record for oid,record in object_resources.xml_records(declarations).items()
                if record['kind']==CALCULATION and record['node'].findtext(Q_PROPS+'/'+Q+'ObjectBelonging') in (None,'Own')}

    before,after=(own_plans(files) for files in (original,target))
    values=predefined_rebinding.changes(before,after,records,{path:target.get(path) for path in changed},lambda _:records)
    if not values:
        return set()
    retained={oid:after[oid] for oid in before.keys() & after.keys() if before[oid]['path']==after[oid]['path']}
    routes=object_resources.routes(retained,codecs={'Predefined'})
    resources={path:target[path] for row in routes.values() if (path:=row['path']) in target
               and configuration_export.file_equal(path,original,target)}
    matched=predefined_rebinding.calculation_references(before,retained,records,resources,lambda _:records,values)
    return {routes[key]['path'] for key in matched}


def value_redirects(source, image, original, target, old, new):
    """Resolve same-name enum and predefined replacements for bodies and streams."""
    import extension_properties

    redirects=extension_properties.enum_redirects(old,new)
    providers={}
    for oid in old.keys() & new.keys():
        prior,current=old[oid],new[oid]
        if (prior['kind'] not in native_predefined_reader.FAMILIES
                or any(prior[field]!=current[field] for field in ('kind','name','path','parent_id'))
                or any(row['node'].findtext(Q_PROPS+'/'+Q+'ObjectBelonging') not in (None,'Own')
                       for row in (prior,current))):
            continue
        providers[oid]=current
    files={}
    for key,route in object_resources.routes(providers,codecs={'Predefined'}).items():
        path=route['path']
        if (key in image.records and path in original
                and not configuration_export.file_equal(path,original,target)):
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


def stage_account_providers(compiler, original, report, target, output, platform, pending, *, compile_target, export_target):
    """Materialize complete provider context and resume the same CFE compilation."""
    projected=project_account_providers(original,target,pending)
    with TemporaryDirectory(prefix='account-provider-cfe-',dir=compiler.work) as temporary:
        work=Path(temporary)
        directory=work/'xml'
        export_snapshot.write_files(directory,projected,exclusive=True,file_backed=True)
        staged=work/'providers.cfe'
        compile_target(compiler,directory,staged,platform,original=original,report=report,stage_providers=False)
        image=extension_image.read(staged)
        if any(provider not in image.records for _,provider in pending.values()):
            raise ValueError('Compiled CFE lacks a requested subkonto provider')
        staged_files,staged_report=export_target(compiler,staged,platform,work/'verified')
        if (staged_files.keys()!=projected.keys() or any(not configuration_export.file_equal(path,staged_files,projected)
                                                         for path in projected)):
            raise ValueError('Intermediate CFE with new subkonto providers differs from its XML')
        options=dict(backend='ibcmd',executable=str(compiler.executable),base_cf=str(staged))
        with ibcmd_backend.Compiler(dict(compiler=options,compiler_timeout_seconds=compiler.timeout_seconds)) as overlay:
            compile_target(overlay,target.base,output,platform,original=staged_files,report=staged_report,
                           source_image=image,stage_providers=False)


def chart_donor(raw, platform, projection, aliases):
    original,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    chart,=original
    kind=chart.tag.removeprefix(Q)
    donor=ET.Element(original.tag,original.attrib)
    node=ET.SubElement(donor,chart.tag,chart.attrib)
    info=chart.find(Q+'InternalInfo')
    if info is None:
        raise ValueError('Predefined chart lacks InternalInfo')
    node.append(deepcopy(info))
    props=ET.SubElement(node,Q+'Properties')
    source=chart.find(Q_PROPS)
    runtime='ChartOfCharacteristicType' if kind==CHARACTERISTIC else kind
    defaults=native_object_profiles.layout(runtime,platform)['defaults']
    fields=(*PROPERTIES,*CHART_FIELDS[kind])
    for field,value in defaults.items():
        if field not in fields:
            ET.SubElement(props,Q+field).text=value
    for field in ('Name',*fields):
        value=source.find(Q+field)
        if value is not None:
            copied=deepcopy(value)
            if field=='Type':
                projection.bind(value,copied,scopes,aliases=aliases,local=True)
            if field=='BaseCalculationTypes':
                del copied[1:]
            props.append(copied)
    if kind==ACCOUNT:
        flags=ET.SubElement(node,Q+'ChildObjects')
        for child in chart.findall(Q+'ChildObjects/*'):
            if child.tag in (Q+'AccountingFlag',Q+'ExtDimensionAccountingFlag'):
                flags.append(deepcopy(child))
    return donor


def project_characteristic_items(resource, projection, aliases):
    text=resource.decode('utf-8-sig')
    xml_compare.document(text)
    original,scopes=xml_namespaces.parse(text)
    projected=deepcopy(original)
    projection.bind(original,projected,scopes,aliases=aliases,local=True)
    return ET.tostring(projected,encoding='utf-8')


def compilation_context(target, resources):
    """Include declared providers of the requested data in the temporary CF."""
    owners={record['id']:record for record in resources.values()}
    pending=list(owners.values())
    for record in pending:
        kind=record['kind']
        providers=set()
        if kind==ACCOUNT:
            reference=record['node'].findtext(Q_PROPS+'/'+Q+'ExtDimensionTypes')
            if reference:
                providers.add((CHARACTERISTIC,reference.strip()))
        elif kind==CALCULATION:
            base=record['node'].findall(Q_PROPS+'/'+Q+'BaseCalculationTypes/*')
            providers.update((CALCULATION,(node.text or '').strip()) for node in base)
            raw=target.get(record['route']['path'])
            if raw is not None:
                names,_=xml_metadata_references.read(raw.decode('utf-8-sig'))
                for reference,role in names:
                    if role=='DesignTimeRef' and reference.startswith(CALCULATION+'.'):
                        owner_kind,name,_,_=metadata_references.reference_name(reference)
                        providers.add((CALCULATION,owner_kind+'.'+name))
        for expected,reference in sorted(providers):
            provider_kind,_,name=reference.partition('.')
            if provider_kind!=expected or not name.isidentifier():
                raise ValueError('Invalid predefined data provider: '+reference)
            stem=configuration_export.folder(provider_kind)+'/'+name
            path=stem+'.xml'
            if path not in target:
                raise ValueError('Missing predefined data provider: '+reference)
            document=ET.fromstring(target[path])
            node,=document
            owner=compiled_graph.identifier(node.get('uuid',''))
            if node.tag!=Q+provider_kind or node.findtext(Q_PROPS+'/'+Q+'Name')!=name:
                raise ValueError('Predefined data declaration differs from '+reference)
            if owner not in owners:
                row=owners[owner]=dict(id=owner,kind=provider_kind,path=path,node=node,
                                       route=dict(path=stem+'/Ext/Predefined.xml'))
                pending.append(row)
    return owners.values()


def compile_streams(compiler, target, resources, platform, *, source_image):
    configuration=ET.fromstring(compiler_type_context.extension_context(
        target['Configuration.xml'],platform,'predefined'))
    children=configuration[0].find(Q+'ChildObjects')
    layout=native_object_profiles.layout('Catalog',platform)
    projection=compiler_type_context.TypeProjection(
        lambda:configuration_export.inventory(target.base,file_backed=True,files=target)[2],
        label='Predefined characteristic type')
    owners=compilation_context(target,resources)
    aliases={name.removeprefix('cfg:'):name.removeprefix('cfg:') for record in owners
             if record['kind'] in CHART_FIELDS for name in compiled_graph.generated_type_aliases(record)}
    files={}
    for record in owners:
        name=record['node'].findtext(Q+'Properties/'+Q+'Name')
        kind=record['kind']
        path=record['route']['path']
        raw=target.get(path)
        if kind in CHART_FIELDS:
            declaration=chart_donor(target[record['path']],platform,projection,aliases)
            if kind==CHARACTERISTIC and raw is not None:
                raw=project_characteristic_items(raw,projection,aliases)
        else:
            _,declaration=compiler_type_context.catalog(configuration,name,layout)
            declaration[0].set('uuid',record['id'])
            source=record['node'].find(Q+'Properties')
            projected=declaration[0].find(Q+'Properties')
            for field in PROPERTIES:
                value=source.findtext(Q+field)
                if value is not None:
                    prop=projected.find(Q+field)
                    if prop is None:prop=ET.SubElement(projected,Q+field)
                    prop.text=value
        ET.SubElement(children,Q+kind).text=name
        files[record['path']]=ET.tostring(declaration,encoding='utf-8')
        if raw is not None:
            files[path]=raw
    for identity,name in projection.references.items():
        _,declaration=compiler_type_context.catalog(configuration,name,layout,reference_type=identity)
        ET.SubElement(children,Q+'Catalog').text=name
        files['Catalogs/'+name+'.xml']=ET.tostring(declaration,encoding='utf-8')
    files['Configuration.xml']=ET.tostring(configuration,encoding='utf-8')
    with TemporaryDirectory(prefix='compiled-predefined-',dir=compiler.work) as temporary:
        work=Path(temporary)
        inputs,output=work/'xml',work/'predefined.cf'
        export_snapshot.write_files(inputs,files,exclusive=True)
        compiler.execute('cf','bootstrap',inputs,output,'--platform',platform,'--base-free')
        with cf_records.open_cf_records(output,file_backed=True) as read:
            result={key:read(key)[1] for key in resources}
            routes={key:dict(owner_id=record['id'],path=record['route']['path'])
                    for key,record in resources.items() if record['kind']==CALCULATION}
            if routes:
                with extension_image.open_records(compiler.base,source_image) as saved:
                    calculation_link_retention.restore_updates(result,routes,source_image.records,
                        lambda keys:{key:saved[key] for key in keys},files=files,
                        read_compiled=lambda keys:{key:read(key)[1] for key in keys})
            for key,record in resources.items():
                owner=record['id']
                body=native.Parser(read(owner)[1].decode('utf-8-sig')).documents()
                compiled_graph.common_identity(body,owner,record['node'].findtext(Q+'Properties/'+Q+'Name'))
                expected=dict(predefined_rebinding.xml_values(target[record['route']['path']]).values())
                if native_predefined_reader.read(result[key],record['kind'])!=expected:
                    raise ValueError('Compiled predefined identities differ from the target: '+key)
    return result


def project_calculations(source, image, target, retained, paths, omitted):
    """Keep the verified native data and give the CFE compiler a readable view."""
    changed={}
    carried=set()
    xml={}
    with extension_image.open_records(source,image) as original:
        for key,path in paths.items():
            if path not in target or key in omitted or key.partition('.')[0] not in image.records:
                continue
            data=retained[key] if key in retained else original[key]
            items=native_predefined_reader.calculation_items(data,key.partition('.')[0])
            projected=calculation_predefined_export.project_stream(data,items)
            if projected is None:
                continue
            if key in retained:
                changed[key]=data
            else:
                carried.add(key)
            retained[key]=projected
            xml[path]=calculation_predefined_export.project_xml(target[path])
    return changed,carried,xml


def recompile(compiler, original, target, output, platform, resources, *, source_image=None, compile_target, export_target,
              recovered_calculations=None, recovered_declarations=(), target_declarations=None, declaration_xml=None,
              recovered_accounts=None, account_bodies=None):
    """Make the stock CFE compiler see verified data of retained owners."""
    submitted={key:record for key,record in resources.items() if record['route']['path'] in target}
    source=compiler.base
    image=source_image or extension_image.read(source)
    original_image=image
    updates=compile_streams(compiler,target,submitted,platform,source_image=image) if submitted else {}
    retained={key:data for key,data in updates.items() if resources[key]['id'] in image.records}
    introduced=updates.keys()-retained.keys()
    omitted=(resources.keys()-submitted.keys())&image.records.keys()
    paths={record['route']['path'] for record in resources.values()}
    if not introduced and (retained or omitted) and all(configuration_export.file_equal(path,original,target)
            for path in (original.keys()|target.keys())-paths):
        extension_image.install_records(source,image,output,retained,omitted=omitted)
        return
    calc_paths={**(recovered_calculations or {}),**{key:resources[key]['route']['path'] for key in retained
                                                   if resources[key]['kind']==CALCULATION}}
    account_paths={path for key,path in (recovered_accounts or {}).items() if path in target and key not in retained}
    account_paths.update(resources[key]['route']['path'] for key in retained if resources[key]['kind']==ACCOUNT
                         and zero_accounts.declared_zero_limit(resources[key]['node']))
    projected_accounts={resources[key]['route']['path'] for key in retained
                        if resources[key]['id'] in (account_bodies or {})}-account_paths
    retained.update(account_bodies or {})
    changed,carried,xml=(project_calculations(source,image,target,retained,calc_paths,omitted)
                         if calc_paths else ({},set(),{}))
    target_declarations=target_declarations or {}
    declaration_xml=declaration_xml or {}
    source_declarations={}
    scope=(set(recovered_declarations)|target_declarations.keys())&image.records.keys()
    if scope:
        with extension_image.open_records(source,image) as records:
            registered=calculation_base_plans.registered_plans(records,image.manifest.root_id,platform)
            if not scope<=registered:
                raise ValueError('Projected calculation declaration is not registered in the source')
            for owner in scope:
                raw=records[owner]
                field,decl=calculation_base_plans.native_list(raw,owner,platform)
                source_declarations[owner]=decl
                if decl.plans:
                    retained[owner]=calculation_base_plans.replace_list(raw,field,())
    with TemporaryDirectory(prefix='predefined-cfe-',dir=compiler.work) as temporary:
        work=Path(temporary)
        if retained or omitted:
            projected=work/'predefined-base.cfe'
            image=extension_image.install_records(source,image,projected,retained,omitted=omitted)
            source=projected
        directory=target.base
        if introduced or xml or declaration_xml or account_paths or projected_accounts:
            directory=work/'compiler-xml'
            excluded={resources[key]['route']['path'] for key in introduced}|account_paths
            projected=target.select(target.keys()-excluded)
            projected.update(declaration_xml)
            if xml or declaration_xml or projected_accounts:
                export=work/'projected-source-xml'
                if projected_accounts:
                    exported,_=export_target(compiler,source,platform,export)
                else:
                    compiler.export_extension(source,export,platform)
                    exported=configuration_export.index_files(export)
                for path in projected_accounts:
                    if not configuration_export.file_equal(path,target,exported):
                        raise ValueError('Projected subkonto lists differ from their requested values: '+path)
                    projected[path]=exported[path]
                for path,body in xml.items():
                    if not configuration_export.file_equal(path,{path:body},exported):
                        raise ValueError('Projected calculation XML differs from its verified resources: '+path)
                    projected[path]=exported[path]
                for path,body in declaration_xml.items():
                    if configuration_export.file_equal(path,{path:body},exported):
                        projected[path]=exported[path]
            export_snapshot.write_files(directory,projected,exclusive=True,file_backed=True)
        needs_restoration=bool(introduced or xml or target_declarations)
        compiled=work/'predefined-owner.cfe' if needs_restoration else output
        request=dict(compiler=dict(backend='ibcmd',executable=str(compiler.executable),base_cf=str(source)),
                     compiler_timeout_seconds=compiler.timeout_seconds)
        with ibcmd_backend.Compiler(request) as overlay:
            try:
                compile_target(overlay,directory,compiled,platform,source_image=image,allow_predefined_retry=False)
            except ibcmd_backend.CompilationRejected as error:
                if error.codes!={'no_changes'} or Path(compiled).exists():
                    raise
                shutil.copyfile(source,compiled)
        if needs_restoration:
            after=extension_image.read(compiled)
            if target_declarations:
                with extension_image.open_records(compiled,after) as records:
                    for owner,decl in target_declarations.items():
                        if source_declarations.get(owner)==decl and image.records[owner]==after.records[owner]:
                            carried.add(owner)
                            continue
                        raw=records[owner]
                        field,observed=calculation_base_plans.native_list(raw,owner,platform)
                        if observed.name!=decl.name or observed.plans:
                            raise ValueError('Compiled calculation plan differs from its projected declaration: '+owner)
                        if decl.plans:
                            changed[owner]=calculation_base_plans.replace_list(raw,field,decl.plans)
            carried={key for key in carried if original_image.records[key]!=after.records[key]}
            additions={key:updates[key] for key in introduced}
            if carried or changed or additions:
                extension_image.restore_packed(compiler.base,original_image,compiled,after,carried,output,
                                               replacements=changed,additions=additions)
            else:
                shutil.copyfile(compiled,output)
