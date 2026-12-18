"""Pin the meaning of historical named values before addressed compilation."""
from crs_tools.exports import configuration_export
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import compiled_graph
from crs_tools.exports import export_coverage
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.changes import metadata_targets
from crs_tools.metadata.forms import native_form_reader
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_predefined_reader
from crs_tools.changes import native_references
from crs_tools.metadata import native_asset_owners, native_streams
from crs_tools.exports import object_xml_changes
from crs_tools.changes import predefined_rebinding
from crs_tools.formats import xml_namespaces

from crs_tools.agent.history_entries import HistoricalRestoreError


RESOURCE_DECLARATIONS = {
    native_form_reader.Q+'Form': ('/Ext/Form.xml', {'Form','CommonForm'}),
    native_asset_owners.SCHEME+'GraphicalSchema': ('/Ext/Flowchart.xml', {'BusinessProcess'}),
}


def reference_inputs(files, selected):
    result = {}
    for path,raw in files.items():
        if not path.endswith('.xml') or b'DesignTimeRef' not in raw:
            continue
        text=raw.decode('utf-8-sig')
        root,_=xml_namespaces.parse(text)
        resource=RESOURCE_DECLARATIONS.get(root.tag)
        if resource is not None:
            suffix,kinds=resource
            if not path.endswith(suffix):continue
            declaration=files.get(path.removesuffix(suffix)+'.xml')
            if declaration is None:continue
            root,_=xml_namespaces.parse(declaration.decode('utf-8-sig'))
            if len(root)!=1 or root[0].tag not in {configuration_export.Q+kind for kind in kinds}:
                continue
        if root.tag!=configuration_export.Q+'MetaDataObject' or len(root)!=1:
            continue
        oid=root[0].get('uuid')
        if oid not in selected:continue
        names={ref for ref in metadata_references.required(text)
               if metadata_references.reference_name(ref)[2]=='predefined'}
        if names:
            result.setdefault(oid,set()).update(names)
    return result


def native_values(oid, kind, key, data, platform):
    objects,image=data['objects'],data['image']
    if oid not in objects or key not in image:
        raise HistoricalRestoreError('Historical predefined reference requires its verified owner stream: '+key)
    identity,=metadata_targets.index({oid:objects[oid]}).targets
    entry=native_references.Entry(identity,image[oid],native_references.feature_ids(objects[oid][0]))
    return native_references.reference_type_id(entry,kind,platform),native_predefined_reader.read(image[key],kind)


def historical_bindings(boundary, inputs):
    found={}
    historical=boundary.history.descriptions_at(inputs,boundary.number,boundary.numbers)
    for oid,names in inputs.items():
        if oid not in historical:
            raise HistoricalRestoreError('Historical predefined reference source is unavailable: '+oid)
        context=boundary.context_at(historical[oid],boundary.number)
        data=object_xml_changes.snapshot_rows(context['snapshots'],oid,declaration_only=True)
        index=metadata_targets.index(data['objects'])
        providers={}
        for ref in sorted(names):
            kind,name,_,item=metadata_references.reference_name(ref)
            matches=index.find({metadata_identifiers.class_id(kind)},name)
            if len(matches)!=1:
                raise HistoricalRestoreError('Historical predefined reference owner is missing or ambiguous: '+ref)
            owner=matches[0]
            if owner.object_id not in providers:
                key=owner.object_id+native_predefined_reader.FAMILIES[kind][1]
                type_id,values=native_values(owner.object_id,kind,key,data,boundary.history.platform)
                providers[owner.object_id]=(key,type_id,values)
            key,type_id,values=providers[owner.object_id]
            if item not in values:
                raise HistoricalRestoreError('Historical predefined reference has no native item: '+ref)
            proof=dict(owner_id=owner.object_id,parent_id=owner.parent_id,stream=key,type_id=type_id,item_id=values[item])
            if found.setdefault(ref,proof)!=proof:
                raise HistoricalRestoreError('Conflicting historical predefined reference identities: '+ref)
    return found


def verify(boundary, files, selected):
    """Resolve each named value against its final provider, including no-op restores."""
    inputs=reference_inputs(files,selected)
    if not inputs:return {}
    proofs=historical_bindings(boundary,inputs)
    providers={}
    current=None
    for ref,proof in sorted(proofs.items()):
        kind,name,_,item=metadata_references.reference_name(ref)
        oid,key=proof['owner_id'],proof['stream']
        if oid not in providers:
            path=metadata_structure.folder(kind)+'/'+name+'.xml'
            route=native_streams.routes(kind)[native_predefined_reader.FAMILIES[kind][1]]
            resource=native_streams.export_path(dict(kind=kind,path=path),route)
            if resource in files:
                if path not in files:
                    raise HistoricalRestoreError('Historical predefined reference requires the selected owner declaration: '+ref)
                root,_=xml_namespaces.parse(files[path].decode('utf-8-sig'))
                node=export_coverage.declaration_node(root,oid,kind,name)
                prefix,_=native_object_profiles.reference_type(kind)
                type_id=compiled_graph.generated_type_aliases(dict(node=node)).get('cfg:'+prefix+'.'+name)
                values={name:value for name,value in predefined_rebinding.xml_values(files[resource]).values()}
            else:
                if current is None:
                    current=boundary.current({row['owner_id'] for row in proofs.values()})
                row=current.get(oid)
                if (row is None or row['deleted'] or (row['class_id'],row['name'],row['parent_id'])!=
                        (metadata_identifiers.class_id(kind),name,proof['parent_id'])):
                    raise HistoricalRestoreError('Historical predefined reference requires restoring its owner: '+ref)
                snapshot=boundary.history.snapshot(row,boundary.head,with_streams=True,selected={key})['snapshot']
                data=object_xml_changes.snapshot_rows([snapshot],oid,declaration_only=True)
                type_id,values=native_values(oid,kind,key,data,boundary.history.platform)
            providers[oid]=type_id,values
        type_id,values=providers[oid]
        if (type_id,values.get(item))!=(proof['type_id'],proof['item_id']):
            raise HistoricalRestoreError('Historical predefined reference has a different identity; restore its owner together: '+ref)
    return proofs
