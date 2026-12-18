"""Complete or preserve the plan and value columns of predefined calculation links."""

from xml.etree import ElementTree as ET

from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_coverage
from crs_tools.metadata import native_values
from crs_tools.repository import cf_versions
from crs_tools.metadata import native_collections
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_predefined_reader as predefined
from crs_tools.changes import xml_compare


KIND = 'ChartOfCalculationTypes'
SUFFIX = predefined.FAMILIES[KIND][1]
LINK_SECTIONS = ('Base','Leading')


def affected_cells(raw, owner):
    return [(identity,section,cell,tuple(value for (value,) in links))
            for identity,_,tables in predefined.calculation_items(raw,owner,compiled=True)
            for section,(cell,links) in tables.items()
            if section in LINK_SECTIONS and links and len(links[0])==1]


def complete_cell(cell, links):
    """Extend the compiler's validated one-column rowset with its plan column."""
    marker, value_type, table=cell
    schema, rows=table[1:3]
    fields=[native.atom(2), schema[1], [native.atom(2), *schema[1][1:]]]
    group=rows[4]
    records=[]
    for row,(plan,_) in zip(group[2:],links):
        value=row[3]
        plan_value=[*value[:2], [value[2][0],native.atom(plan)]]
        records.append([*row[:2],native.atom(2),plan_value,value,row[-1]])
    expanded=[rows[0],native.atom(2),*rows[2:4],native.atom(1),native.atom(2),[*group[:2],*records],*rows[5:]]
    return native.render_native_text([marker,value_type,[table[0],fields,expanded,*table[3:]]])


def resolved_links(files, read_compiled):
    folder=metadata_structure.folder(KIND)
    providers={}

    def resolve(reference):
        kind,name,category,item=native_values.reference_name(reference)
        if kind!=KIND or category!='predefined':
            raise ValueError('Invalid predefined calculation reference: '+reference)
        if name not in providers:
            path=folder+'/'+name+'.xml'
            if path not in files:raise ValueError('Missing target calculation plan: '+name)
            declaration=ET.fromstring(files[path])
            if len(declaration)!=1 or not declaration[0].get('uuid'):
                raise ValueError('Missing target calculation plan identity: '+name)
            owner=native_identity.identifier(declaration[0].get('uuid'))
            export_coverage.declaration_node(declaration,owner,KIND,name)
            key=owner+SUFFIX
            items=predefined.calculation_items(read_compiled({key})[key],owner,compiled=True)
            providers[name]=(owner,{name:identity for identity,name,_ in items})
        owner,items=providers[name]
        if item not in items:raise ValueError('Missing target predefined calculation item: '+reference)
        return owner,items[item]

    return resolve


def restore_resource(raw, source, owner, cells, target, resolve):
    xml_compare.file_document('Ext/Predefined.xml',target)
    xml=ET.fromstring(target)
    p=xml_compare.PREDEF
    items={row.get('id'):row for row in xml}
    original=source.decode('utf-8-sig') if source is not None else ''
    rows={identity:tables for identity,_,tables in predefined.calculation_items(source,owner)} if source is not None else {}
    edits=[]
    for identity,section,candidate,values in cells:
        if identity not in items:
            raise ValueError('Compiler returned an undeclared calculation item: '+identity)
        references=items[identity].findall(p+section+'/'+p+'CalculationType')
        links=tuple(resolve((node.text or '').strip()) for node in references)
        if tuple(value for _,value in links)!=values:
            raise ValueError(f'Compiler returned different {section} references for calculation item {identity}')
        saved,prior=rows.get(identity,{}).get(section,(None,()))
        replacement=original[saved.start:saved.end] if links==prior else complete_cell(candidate,links)
        edits.append((candidate.start,candidate.end,replacement))
    result=splice(raw,raw.decode('utf-8-sig'),edits)
    predefined.calculation_items(result,owner)
    return result


def selected_resources(resources):
    return {key:route['owner_id'] for key in resources['whole']
            if (route:=resources['routes'][key])['kind']==KIND and route['codec']=='Predefined'}


def supplied_resources(resources, data, structure, changed):
    """Choose whole changed resources of retained, identified calculation plans."""
    plan=structure['plan']
    candidates=selected_resources(resources)
    retained=set(plan['object_ids'])-set(plan['new_ids'])-plan.get('relocated_objects',{}).keys()
    return {key:resources['routes'][key] for key in candidates.keys()&changed
            if candidates[key] in retained and key in data['entries']
            and key==candidates[key]+SUFFIX and data['entries'][key]['owner_id']==candidates[key]
            and resources['routes'][key]['path'] in structure['files']}


def workspace_routes(data, owners, changed_paths, *, existing=True):
    """Bind changed whole files to canonical calculation plan streams."""
    result={}
    for owner in owners:
        definition=data['objects'].get(owner,{}).get('definition')
        key=owner+SUFFIX
        if not definition or definition['kind']!=KIND:
            continue
        if existing and data['entries'].get(key,{}).get('owner_id')!=owner:
            continue
        path=definition['path'].removesuffix('.xml')+'/Ext/Predefined.xml'
        if path in changed_paths:
            result[key]=dict(owner_id=owner,path=path)
    return result


def stored_workspace_routes(data, plan, changed_paths):
    owners=set(plan['object_ids'])-set(plan['new_ids'])-plan.get('relocated_objects',{}).keys()
    return workspace_routes(data,owners,changed_paths)


def donor_creations(donor, routes):
    """Select new plans declared by the donor, leaving other plans to ibcmd."""
    if not routes:return {}
    from crs_tools.formats import cf_records

    versions=cf_versions.versions(cf_records.read_records(donor,{'versions'})['versions'])
    return {key:route for key,route in routes.items() if key in versions or route['owner_id'] in versions}


def read_supplied_resources(donor, root_id, routes, read_body, *, creation_platform=None):
    """Bind each resource to its plan body and parse every native link."""
    from crs_tools.formats import cf_records

    owners={route['owner_id'] for route in routes.values()}
    bodies=read_body(owners)
    needed=owners|routes.keys()|{'root','versions'}
    if creation_platform is not None:needed.add(root_id)
    supplied=cf_records.read_records(donor,needed)
    cf_records.require_resource_root(supplied['root'],root_id)
    bom=b'\xef\xbb\xbf'
    versions=cf_versions.versions(supplied['versions'])
    if not routes.keys()<=versions.keys():raise ValueError('resource_cf omitted a selected resource version')
    if creation_platform is not None:
        from crs_tools.metadata import metadata_identifiers

        cls=metadata_identifiers.class_id(KIND)
        _,groups,_=native_collections.groups(supplied[root_id],root_id,'Configuration',creation_platform,{cls})
        if not owners<=set(groups.get(cls,())):
            raise ValueError('resource_cf did not register a new calculation plan in the configuration')
    for key,route in routes.items():
        owner=route['owner_id']
        if bodies[owner].removeprefix(bom)!=supplied[owner].removeprefix(bom):
            raise ValueError('resource_cf changed the declaration of a selected calculation plan: '+route['path'])
        predefined.calculation_items(supplied[key],owner)
    return {key:supplied[key] for key in routes},{key:versions[key] for key in routes}


def restore_updates(updates, routes, source_names, read_source, *, files, read_compiled):
    """Repair only complete, selected files and leave the final XML check in place."""
    resolve=resolved_links(files,read_compiled)
    for key in sorted(routes.keys() & updates.keys()):
        route=routes[key]
        owner=route['owner_id']
        raw=updates[key]
        cells=affected_cells(raw,owner)
        if not cells:continue
        source=read_source({key})[key] if key in source_names else None
        updates[key]=restore_resource(raw,source,owner,cells,files[route['path']],resolve)
