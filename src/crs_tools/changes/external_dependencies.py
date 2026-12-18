"""Check retained form/schema streams against removed metadata identities."""
import uuid
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.repository import external_data
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_object_profiles as profiles
from crs_tools.changes import serialization_context as contexts
from crs_tools.metadata import native_streams, native_asset_owners, compiled_graph
from crs_tools.changes import metadata_type_references
from crs_tools.metadata import native_resource_references
from crs_tools.repository import repository_metadata


DIRECT_RESOURCE_ROLES = frozenset(native_resource_references.READERS) | {'rights'}


def picture_ids(owners):
    return {row.get('object_id',oid) for oid,row in (owners or {}).items() if row['kind']=='CommonPicture'}


def direct_resource_references(role,raw,owners=None):
    """Read UUID links from a resource with a known direct native layout."""
    if role == 'rights':
        from crs_tools.changes.role_rights_native import file_references
        return set(file_references(raw))
    if role == 'graphical-template':
        return native_resource_references.graphical_template_links(raw,picture_ids=picture_ids(owners))[0]
    if role == 'flowchart':
        return native_resource_references.flowchart_links(raw,picture_ids=picture_ids(owners))[0]
    return native_resource_references.references(role,raw)


def watched(metadata):
    kind=ids.class_labels().get(s.val(metadata[2]),'')
    if kind in profiles.profiles() and any(rule.get('relation_flag',0) is None for rule in profiles.layout(kind).get('reference_values',{}).values()):return True
    if not kind or s.val(metadata[11][0])=='0':return False
    return any(native_streams.route_role(row) in native_streams.STRUCTURED_ROLES
               for row in native_streams.routes(kind).values())


def has_watchers(objects,removed=()):
    removed=set(removed)
    return any(oid not in removed and watched(docs[0]) for oid,docs in objects.items())


def form_ids(raw):
    from crs_tools.metadata.forms import native_form_reader
    from crs_tools.changes.form_conditional_appearance import native_style_ids

    item_classes = {ids.group_id(name) for name in ('ManagedFormUI','ManagedFormCommand')}
    result=set()
    body = native_form_reader.bundle(raw)
    event_atoms={id(atom) for row in body[1] for atom in native_form_reader.form_event_identities(row)}
    def visit(node):
        if isinstance(node,list):
            if (len(node)==2 and all(isinstance(item,s.Atom) and not item.quoted for item in node)
                    and s.val(node[0]).lstrip('-').isdecimal() and s.val(node[1]) in item_classes):return
            for child in node:visit(child)
        elif not node.quoted and id(node) not in event_atoms:
            try:
                value=str(uuid.UUID(s.val(node)))
                if value!=s.ZERO:result.add(value)
            except ValueError:pass
    visit(body)
    result.update(native_style_ids(body))
    return result


def stream_ids(kind,body,raw,owners=None):
    if kind=='Role':
        return direct_resource_references('rights',raw)
    if kind.endswith('Form'):
        return form_ids(raw)
    code=native_streams.template_content_code(kind,body)
    if code=='8':
        return direct_resource_references('graphical-template',raw,owners)
    if code not in ('6','7'):return set()  # Other template formats are preserved without reference analysis.
    from crs_tools.formats import schema_content
    styles={}
    for oid,row in (owners or {}).items():
        if row['kind']!='StyleItem':continue
        name=row['name'];owner=row.get('object_id',oid)
        if name in styles and styles[name]!=owner:raise ValueError('Ambiguous StyleItem name in resource context: '+name)
        styles[name]=owner
    return schema_content.references(raw,appearance=code=='7',styles=styles)


def stream_references(kind, object_id, body, streams, owners=None,*,partial=False):
    """Read links only in supported structured streams; payloads are decoded."""
    roles=native_streams.roles(kind,object_id,streams,owners)
    if not partial and native_streams.family(kind) in ('Form','CommonForm') and object_id+'.0' not in streams:
        raise ValueError('Missing managed form interface stream: '+object_id)
    result=set()
    for name,role in roles.items():
        if role in ('managed-form','rights','template-content'):
            result.update(stream_ids(kind,body,streams[name],owners))
        elif role=='calculation-predefined':
            from crs_tools.metadata import native_predefined_reader
            result.update(native_predefined_reader.calculation_references(streams[name]))
        elif role in native_resource_references.READERS:
            result.update(direct_resource_references(role,streams[name],owners))
    return result


def compiled_targets(index, removed, targets):
    """Expand deletion identities from declarations proved against source CF."""
    removed=set(removed);result=set(targets)
    if not removed<=index.inventory.keys():raise ValueError('Deleted object is absent from bound source CF')
    owners=removed|{index.feature_owners[value] for value in result if value in index.feature_owners}
    for oid in sorted(owners):
        record=index.inventory[oid]
        facts=index.facts(oid)
        if oid in removed:
            result.add(oid);result.update(facts.features);result.update(facts.generated)
        else:
            for owner,generated in compiled_graph.generated_owners(record).items():
                if owner in result:result.update(generated)
    return result


def validate(request,objects,removed,targets,changed,*,compiled_image=None):
    """changed maps UUID to final (docs, body, compressed streams) tuples."""
    removed=set(removed);targets=set(targets)
    if not targets:return
    watchers={oid for oid,docs in objects.items() if oid not in removed and watched(docs[0])}
    watchers.update(oid for oid,entry in changed.items() if oid not in removed and watched(entry[0][0]))
    if not watchers and compiled_image is None:return
    if '_source_types' not in request:raise ValueError('Deletion validation requires a bound source CF index')
    source=request['_source_types']
    targets=compiled_targets(source,removed,targets)
    if compiled_image is not None:
        retained=sorted((objects.keys() | changed.keys()) - removed)
        bodies=((oid,changed[oid][1] if oid in changed else compiled_image[oid]) for oid in retained)
        metadata_type_references.validate_final_types(bodies,targets & source.owners.keys())
    if watchers:
        validate_streams(request,objects,watchers,targets,changed)


def validate_streams(request,objects,watchers,targets,changed):
    source=request['_source_types'];source_owners=native_asset_owners.assets(source)
    final=request.get('_compiled_types',source);final_owners=native_asset_owners.assets(final)
    styles=native_asset_owners.style_reference_owners(source_owners,final_owners,targets)
    source_assets={**source_owners,**styles}
    final_assets={**final_owners,**styles} if final is not source else source_assets

    def selected(oid,name):
        kind=ids.class_labels()[s.val(objects[oid][0][2])]
        return native_streams.roles(kind,oid,[name],source_owners)[name] in native_streams.STRUCTURED_ROLES

    needed=watchers & objects.keys()
    version=None
    snapshots=None
    if needed:
        if contexts.has_storage(request):
            version=external_data.version_index(contexts.storage(request,'External dependencies require current version storage'))
            if needed-version.entries.keys():raise ValueError('Object missing or malformed version manifest')
        else:
            snapshots=request.get('snapshots')
            if not isinstance(snapshots,dict) or not needed<=snapshots.keys():
                raise ValueError('External dependencies require complete current snapshots or version storage')
    for oid in sorted(watchers):
        streams={};body=None
        if oid in needed:
            storage=version if version is not None else contexts.decode(snapshots[oid],'Invalid external dependency snapshot')
            (_,docs,packed,streams),=external_data.iter_native(storage,{oid},stream_filter=selected)
            m=objects[oid][0];stored=docs[0]
            fields=lambda row:(s.val(row[2]),s.val(row[3]),int(s.val(row[5])),
                               repository_metadata.version_bytes(row,7),repository_metadata.version_bytes(row,8))
            if fields(stored)!=fields(m):raise ValueError('External dependency storage/context mismatch')
            if native_streams.identities(stored)!=native_streams.identities(m):raise ValueError('External dependency feature ownership mismatch')
            if repository_metadata.stream_versions(stored)!=repository_metadata.stream_versions(m):
                raise ValueError('External dependency source stream version mismatch')
            body=s.inflate(packed)
            del packed
        if oid in changed:
            docs,body,payloads=changed[oid][:3]
            streams.update(payloads);m=docs[0]
            group=m[11];expected={s.val(name) for name in group[1::2]}
            if len(group)!=1+2*int(s.val(group[0])) or len(expected)!=int(s.val(group[0])):raise ValueError('Invalid final external dependency stream map')
            streams={key:value for key,value in streams.items() if key in expected}
        else:m=objects[oid][0]
        kind=ids.class_labels()[s.val(m[2])]
        if kind in profiles.profiles():
            rules=[rule for rule in profiles.layout(kind,request['platform']).get('reference_values',{}).values() if rule.get('relation_flag',0) is None]
            if rules:
                parsed=s.Parser(body.decode('utf-8-sig')).documents()
                if len(parsed)!=1:raise ValueError('Unsupported native dependency body')
                found={str(uuid.UUID(s.val(native_at(parsed[0],rule['path'])))) for rule in rules} & targets
                if found:raise ValueError('Final native property references deleted metadata: '+oid+'; '+','.join(sorted(found)))
        index=final if oid in changed else source;index.facts(oid)
        owners=final_assets if oid in changed else source_assets
        roles=native_streams.roles(kind,oid,streams,owners)
        decoded={name:s.inflate(raw) for name,raw in streams.items() if roles[name] in native_streams.STRUCTURED_ROLES}
        found=stream_references(kind,oid,body,decoded,owners) & targets
        del decoded
        if found:raise ValueError('Final external stream references deleted metadata: '+oid+'; '+','.join(sorted(found)))


def retired_identities(records,targets,removed=()):
    """Retired stored, inline and generated identities from whole declarations."""
    retired=set(removed)
    for oid,record in records.items():
        features=set(compiled_graph.features(record))
        if oid in retired:missing=features
        elif oid in targets:missing=features-set(compiled_graph.features(targets[oid]))
        else:missing=set()
        retired.update(missing)
        for owner,generated in compiled_graph.generated_owners(record).items():
            if owner in retired:retired.update(generated)
    return retired


def rebound_identities(records,targets,*,inline_owners=None):
    """Source identities whose canonical path now resolves to another object."""

    occupants={record['path']:oid for oid,record in targets.items()}
    surviving=records.keys() & targets.keys()
    if inline_owners is None:inline_owners=surviving
    result=set()
    for oid in surviving:
        record=records[oid]
        target=targets[oid]
        successor=occupants.get(record['path'])
        if successor is not None and successor!=oid:
            result.update((oid,*compiled_graph.features(record),*compiled_graph.generated(record)))
        elif oid in inline_owners and record['node'] is not target['node']:
            before=compiled_graph.named_features(record)
            after=compiled_graph.named_features(target)
            rebound={before[path] for path in before.keys()&after.keys() if before[path]!=after[path]}
            rebound.intersection_update(after.values())
            if rebound:
                result.update(rebound)
                generated=compiled_graph.generated_owners(record)
                result.update(value for feature in rebound for value in generated.get(feature,()))
    return result


def rebinding_identities(records,targets,removed=()):
    return retired_identities(records,targets,removed)|rebound_identities(records,targets)


def retargeted(records,targets,entries,whole,read_source,removed=(),*,identities=None):
    """Whole submitted resources must rebind references with a changed target.

    An unchanged readable name can now denote a replacement UUID. Only stock
    compiler output may update that link; unsubmitted resources stay untouched.
    """
    if identities is None:identities=rebinding_identities(records,targets,removed)
    if not identities:return {}
    assets=native_asset_owners.asset_owners(records);keys={}
    for key in whole:
        if key not in entries:continue
        owner=entries[key]['owner_id'];record=records.get(owner)
        if record is None:continue
        role=native_streams.roles(record['kind'],owner,[key],assets)[key]
        if role in native_streams.STRUCTURED_ROLES:keys[key]=owner
    if not keys:return {}
    image=read_source(set(keys)|set(keys.values()));result={}
    for key,owner in keys.items():
        found=stream_references(records[owner]['kind'],owner,image[owner],{key:image[key]},assets,partial=True)&identities
        if found:result[key]=sorted(found)
    return result
