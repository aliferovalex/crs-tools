"""Project verified names in repository-owned native resources."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.metadata import metadata_structure
from crs_tools.changes import exchange_content_name_projection
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.metadata.native_asset_owners import routes
from crs_tools.metadata import index_selectors
from crs_tools.changes import role_rights_members
from crs_tools.changes import xml_metadata_references


CODECS=frozenset({'ExchangePlanContent','Aggregates','AdditionalIndexes'})
PATHS={kind:{row['path'] for row in native_streams.routes(kind).values() if row['codec'] in CODECS}
       for kind in role_rights_members.OWNER_KINDS|index_selectors.ROUTES.keys()|{'ExchangePlan'}}
FOLDERS={metadata_structure.folder(kind):kind for kind in PATHS}
Q='{'+xml_metadata_references.EXTERNAL+'}'


def accepts(path,kind=None):
    parts=path.split('/')
    if len(parts)!=4:
        return False
    family=FOLDERS.get(parts[0])
    return (kind is None or family==kind) and '/'.join(parts[2:]) in PATHS.get(family,())


def aggregate_sites(root,_):
    if root.tag==Q+'AccumulationRegisterAggregates':
        for row in root.findall(Q+'Aggregate'):
            for dimension in row.findall(f'{Q}Dimensions/{Q}Dimension'):
                if set(dimension.attrib)=={'ref'} and not len(dimension):
                    yield dimension,(row.get('id'),dimension.get('ref'))


def project_aggregates(names,owner,previous,current,read):
    def resolve(sites):
        candidates={(aggregate,ref) for aggregate,ref in sites
                    if ref in names.renamed and names.old[ref][1]==owner
                    and names.old[ref][2][:1]==('Dimension',)}
        if not candidates:
            return {}
        rows=set()
        dimensions=native_resource_references.aggregates(read(),aggregate_ids=rows)
        return {(row,ref):name for row,ref in candidates if row in rows
                if (name:=names.change(ref,dimensions)) is not None}

    return xml_metadata_references.project_matching_names(previous,current,aggregate_sites,resolve,attribute='ref')


def index_sites(root,_):
    if root.tag!=Q+'AdditionalIndexes':
        return
    for row in root.findall(Q+'AdditionalIndex'):
        identity=row.get('id')
        table=row.find(Q+'Table')
        if table is None or table.attrib or len(table) or not table.text:
            continue
        yield table,(identity,table.text,'Table','')
        for group in ('IndexedFields','AdditionalFields'):
            for field in row.findall(f'{Q}{group}/{Q}Field'):
                if not field.attrib and not len(field) and field.text:
                    yield field,(identity,table.text,group,field.text)


def project_indexes(names,owner,previous,current,read):
    if not any(names.old[ref][1]==owner for ref in names.renamed):
        return previous,current

    def resolve(sites):
        rows={row.identity:row for row in native_resource_references.additional_index_rows(read())}
        edits={}
        for identity,label,group,field in sites:
            row=rows.get(identity)
            parts=label.split('.')
            table=label if len(parts)==2 else '.'.join((*parts[:2],'TabularSection',parts[2])) if len(parts)==3 else None
            if row is None or table is None or names.old.get(table,())[:2]!=(row.table,owner):
                continue
            final=names.change(table,{row.table}) or table
            final_label=final.replace('.TabularSection.','.',1)
            if group=='Table':
                if final!=table:
                    edits[identity,label,group,field]=final_label
            else:
                selectors=row.indexed_fields if group=='IndexedFields' else row.additional_fields
                if name:=names.field_name(table,final,field,selectors):
                    edits[identity,label,group,field]=name
                    edits[identity,final_label,group,field]=name
        return edits

    return xml_metadata_references.project_matching_names(previous,current,index_sites,resolve)


def project_file(names,owner,codec,previous,current,old_path,path,read):
    if codec=='Aggregates':
        return project_aggregates(names,owner,previous,current,read)
    if codec=='AdditionalIndexes':
        return project_indexes(names,owner,previous,current,read)
    return exchange_content_name_projection.project_file(names,previous,current,old_path,path,read)


def project_complete(names,before,bindings,source,target,baseline_files,target_files):
    originals=routes(source,codecs=CODECS)
    comparison,updates={},{}
    for key,route in routes(target,codecs=CODECS).items():
        prior=originals.get(key)
        if prior is None or prior['owner_id']!=route['owner_id'] or prior['codec']!=route['codec'] or key not in before:
            continue
        old_path,path=prior['path'],route['path']
        if bindings.get(old_path)!=key or path not in target_files:
            continue
        old,new=baseline_files[old_path],target_files[path]
        original,effective=project_file(names,route['owner_id'],route['codec'],old,new,old_path,path,lambda:before[key])
        if original!=old:
            comparison[old_path]=original
        if effective!=new:
            updates[path]=effective
    return comparison,updates


def project_covered(names,data,target,frozen,originals,read):
    candidates={path for path in originals if accepts(path)}
    if not candidates:
        return {}
    labels=metadata_identifiers.class_labels()
    updates={}
    for key,entry in data['entries'].items():
        current=target['entries'].get(key,{})
        paths=candidates.intersection(current.get('outputs',()))
        owner=entry['owner_id']
        if len(paths)!=1 or current['owner_id']!=owner or entry['status']!='supported' or len(entry['outputs'])!=1:
            continue
        prior_owner=data['objects'][owner]
        current_owner=target['objects'].get(owner)
        kind=labels.get(prior_owner['class_id'])
        route=native_streams.routes(kind).get(key[len(owner):]) if kind else None
        if (route is None or route['codec'] not in CODECS or not key.startswith(owner)
                or current_owner is None or current_owner['class_id']!=prior_owner['class_id']):
            continue
        path,=paths
        old_path,=entry['outputs']
        definition=current_owner['definition']
        canonical=native_streams.export_path(definition,route) if definition else old_path
        file=data['files'].get(old_path)
        if not accepts(old_path,kind) or path!=canonical or file is None or file['owner_ids']!=[owner]:
            continue
        old=frozen_bytes(frozen,old_path,file)
        new=originals[path]
        _,effective=project_file(names,owner,route['codec'],old,new,old_path,path,lambda:read(key))
        if effective!=new:
            updates[path]=effective
    return updates
