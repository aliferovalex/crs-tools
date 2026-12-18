"""Compile whole resources in a temporary, registered CFE scope."""
import copy
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from crs_tools.changes import bootstrap_context
from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_metadata
from crs_tools.exports import configuration_export
from crs_tools.exports import export_snapshot
from crs_tools.changes import extension_body_relations
from crs_tools.changes import extension_commit
from crs_tools.changes import extension_form_relations
from crs_tools.changes import extension_identity_projection
from crs_tools.changes import extension_image
from crs_tools.changes import extension_lifecycle
from crs_tools.build import extension_preparation
from crs_tools.exports import extension_export
from crs_tools.changes import extension_resource_relations
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.metadata import native_configuration_reader
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_streams
from crs_tools.changes import object_changes
from crs_tools.changes import object_resources
from crs_tools.exports import object_xml_changes
from crs_tools.changes import opaque_templates
from crs_tools.exports import partial_baseline
from crs_tools.changes import predefined_rebinding
from crs_tools.cache import repository_cache
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references


def export_scope(request,work,members,root):
    base=work/'source.cfe'
    extension_image.write_compiler_scope(base,members,root,request['platform'])
    source_image=extension_image.read(base)
    options=dict(backend='ibcmd',executable=request['executable'],base_cf=str(base))
    compiler=dict(compiler=options,compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(compiler) as handle:
        files,report=extension_export.reverse_export(handle,base,request['platform'],work/'original')
    return base,source_image,files,report


def compile_scope(request,work,base,files,original,target):
    working=work/'target'
    export_snapshot.write_files(working,{**files.select(files.keys()-original.keys()),**target},exclusive=True)
    candidate=work/'candidate.cfe'
    options=dict(platform=request['platform'],executable=request['executable'],
                 compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    result,image,_=extension_preparation.compile_verified(options,base,working,candidate,
                                                          original_xml=work/'verified-original')
    return working,candidate,result,image


def review_files(request,kind,original,target):
    changed={name for name in original.keys()|target.keys() if not xml_compare.file_equal(
        name,original.get(name),target.get(name))}
    return dict(schema=1,object_id=request['object_id'],kind=kind,repository_version=request['sources']['repository_version'],
                source_version=request['expected_version'],has_changes=bool(changed),captured=False,committed=False,
                complete_cf_required=False,changed_files=sorted(changed&target.keys()),
                deleted_files=sorted(changed-target.keys()),diff=''.join(
                    object_changes.comparison_record(original.get(name),target.get(name),name,
                                                     include_payloads=False).get('diff','') for name in sorted(changed)))


def verified_records(context,names):
    """Validate packed tokens before consuming either a resource or its supporting data."""
    records=context.read(names)
    for key in names:
        oid=context.owners[key]
        header=context.frames[oid].saved[0]
        if repository_metadata.revision(header)!='6':
            raise ValueError('Mixed repository revisions in addressed extension')
        if key==oid:continue
        versions=repository_metadata.stream_versions(header)
        repository_cache.check_packed_stream(key,versions[key],context.packed_digests[key])
    return records


def inferred_consumers(context,records,linked,target,platform):
    """Discover typed substitutions without synthesizing XML for the consumers."""
    providers={r['owner_id']:records[r['owner_id']] for r in linked.values() if r['codec']=='Predefined'}
    if not providers:return {}

    def read(keys):
        return verified_records(context,keys)

    def native_type(oid,kind):
        return metadata_references.provider_reference_type(oid,kind,context.objects,context.image[oid],platform)

    values=predefined_rebinding.changes(providers,providers,context.owners,target,read,native_type=native_type)
    replacements={name:row for name,row in values.items() if row['after'] is not None}
    affected=object_resources.addressed_predefined_consumers(context,replacements,(),platform,read=read)
    for key,(codec,refs) in affected.items():
        if codec!='Predefined':continue
        oid=context.owners[key]
        links=native.metadata_relations(context.objects[oid][0][14])
        required={replacements[ref]['owner_id'] for ref in refs}-{oid}
        if any(links.get(provider)!=0 for provider in required):
            raise ValueError('Missing source relation for a dependent extension chart: '+key)
    bodies=predefined_rebinding.dependent_source_bodies(replacements,context.objects,context.iter_bodies,
                                                       include_providers=True)
    return {key:codec for key,(codec,_) in affected.items()}|dict.fromkeys(bodies,'Declaration')


def linked_context(context,records,linked,target,platform):
    """Resolve both sides before projecting the source registrations."""
    selection=bootstrap_context.Selection(context.data,context.frozen,[],{},include_root=False)
    providers=set()
    streams=set()

    def support_records(names):
        streams.update(name for name in names if name!=context.owners[name])
        return verified_records(context,names)

    for key,route in linked.items():
        oid=route['owner_id']
        providers.update(native.metadata_relations(context.objects[oid][0][14]).keys() & context.objects.keys())
        # A BSL-only edit uses the retained form layout and its source providers.
        data=target.get(route['path']) if route['codec']=='ManagedForm' else target[route['path']]
        text=data.decode('utf-8-sig') if data is not None else None
        if route['codec']=='Template':
            references=xml_metadata_references.template_providers(text)
            for path,optional in references['paths']:
                selection.reference('.'.join(part for pair in path for part in pair),key,
                                    'OptionalStyleItemReference' if optional else None)
            for value in references['style_ids']:
                selection.reference(value,key,'NativeStyleItemReference')
        elif text is not None:
            references,types=xml_metadata_references.read(text)
            for value,kind in references:
                selection.reference(value,key,kind)
            for path in xml_metadata_references.type_provider_paths(types):
                selection.reference('.'.join(part for pair in path for part in pair),key)
        if route['codec'] in ('Flowchart','Predefined','ManagedForm'):
            verified_records(context,{oid,key} if key in context.owners else {oid})
            metadata_references.resource_predefined_context(oid,route['kind'],route['codec'],key,
                context.objects,context.image,platform,support_records)
    for oid,codecs in selection.resources.items():
        if 'Predefined' in codecs:
            kind=context.data['objects'][oid]['definition']['kind']
            streams.update(oid+suffix for suffix,rule in native_streams.routes(kind).items()
                           if rule['codec']=='Predefined' and oid+suffix in context.owners)
    inferred=inferred_consumers(context,records,linked,target,platform)
    for key,codec in inferred.items():
        oid=context.owners[key]
        if key.partition('.')[0]!=oid:raise ValueError('Wrong owner for inferred extension consumer: '+key)
        providers.update(native.metadata_relations(context.objects[oid][0][14]).keys() & context.objects.keys())
        if codec=='Declaration':
            providers.add(oid)
            verified_records(context,{oid})
            metadata_references.source_predefined_context(oid,context.objects,context.image,platform,support_records)
        else:
            streams.add(key)
            kind=context.data['objects'][oid]['definition']['kind']
            metadata_references.resource_predefined_context(oid,kind,codec,key,context.objects,context.image,
                                                            platform,support_records)
    providers.update(context.owners[key] for key in streams)
    return providers|selection.used,streams,inferred


def scope_members(context,owners,routes,platform,linked,target):
    root=context.root
    context.load(root)
    documents=native.Parser(context.image[root].decode('utf-8-sig')).documents()
    common=native_configuration_reader.structural_common_properties(documents,root,platform,include_extension=True)
    if not native_configuration_reader.extension_registrations(common):
        return None
    groups=native_configuration_reader.stored_collections(documents,root,platform,include_extension=True)
    languages=groups.get(metadata_identifiers.class_id('Language'),())
    existing=set(routes)&context.owners.keys()
    for key in existing:
        if context.owners[key]!=routes[key]['owner_id']:
            raise ValueError('Extension stream belongs to another object: '+key)
    providers,support,inferred=linked_context(context,owners,linked,target,platform) if linked else (set(),set(),{})
    context.load_prerequisites(set(owners)|set(languages)|providers,include_extension=True)
    children=context.active-{root}
    image=verified_records(context,children|existing|support|{root})
    frames={key:context.frames[key].saved[0] for key in children|{root}}
    for oid in set(owners)|{context.owners[key] for key in inferred}:
        compiled_metadata.verify_update_owner(context.frames[oid],oid,context.objects,root,platform,
                                              image.get,include_extension=True)
    _,projected=object_xml_changes.project_extension_scope(image,frames,children,platform)
    for oid in inferred.keys()&projected.keys():
        if projected[oid]!=image[oid]:
            raise ValueError('Projected extension scope omits registrations of a rebound declaration: '+oid)
    return {**image,**projected},inferred


def bind_files(routes,paths):
    bindings={}
    for path in paths:
        keys=[key for key,route in routes.items() if object_resources.matches(route,path)]
        if len(keys)!=1:raise ValueError('No unique extension resource binding: '+path)
        bindings[path]=keys[0]
    return bindings


def independent_stream(kind,rule):
    # Predefined items can be referenced by identity even without outgoing links.
    if rule['codec']=='Predefined' or rule['codec'] in native_streams.STRUCTURED_CODECS:
        return False
    return extension_lifecycle.direct_stream_route(kind,rule) or extension_lifecycle.compound_stream_route(kind,rule)


def linked_stream(kind,rule):
    if rule['codec']=='ManagedForm':
        return True
    if rule['codec']=='Template':
        return rule.get('template_type') in extension_resource_relations.STRUCTURED_TEMPLATES
    if rule['codec']=='Predefined':
        return extension_lifecycle.compound_stream_route(kind,rule)
    return extension_resource_relations.RESOURCE_CODECS.get(kind)==rule['codec']


def resource_routes(context,records,snapshot):
    def supported(kind,rule):
        return independent_stream(kind,rule) or linked_stream(kind,rule)
    available=object_resources.routes(records,allow_route=supported)
    for oid,row in records.items():
        if row['kind'] not in extension_lifecycle.TEMPLATES:continue
        context.load(oid)
        route=opaque_templates.native_route(oid,row['kind'],row['name'],row['path'],context.image[oid])
        if route is None:continue
        key,rule=route
        if rule['template_type'] in extension_resource_relations.TEMPLATE_TYPES:
            available[key]=rule
    return {key:row for key,row in available.items() if row['path'] in snapshot or
            (row['codec']=='ManagedForm' and row['path'][:-4]+'/Module.bsl' in snapshot)}


def verify_rebound_bodies(binding,base,candidate,compiled,files,after,platform,context,bodies):
    """Require the full declaration verifier even when its XML was not submitted."""
    declarations={}
    for oid in bodies:
        path=context.data['objects'][oid]['definition']['path']
        if path not in files or path not in after:
            raise ValueError('Missing rebound extension declaration: '+oid)
        declarations[oid]=files[path],after[path]
    edits,_=extension_body_relations.prepare(binding,base,candidate,compiled,files,after,declarations,
                                             platform,objects=context.objects,rebound=bodies)
    if edits.keys()!=bodies or any(not edit.rebound for edit in edits.values()):
        raise ValueError('Missing proof for rebound extension declaration')
    for oid,edit in edits.items():
        if native.metadata_relations(edit.relations)!=native.metadata_relations(context.objects[oid][0][14]):
            raise ValueError('Rebound declaration changed its source relations: '+oid)


def verify_relations(objects,base,image,candidate,compiled,files,after,result,platform,*,context=None,derived=None):
    """Bind the full CFE resource verifier to the retained native scope."""
    records={}
    for name in image.records:
        oid=name.partition('.')[0]
        if oid in objects:
            records[name]=dict(class_id=native.val(objects[oid][0][2]),object_id=oid)
    binding=SimpleNamespace(image=image,root_id=image.manifest.root_id,records=records,owners={oid:oid for oid in records if oid in objects},
                            documents=lambda:objects)
    predefined=result.get('verified_predefined_streams',())
    derived=derived or {}
    forms={key for key,codec in derived.items() if codec=='ManagedForm'}
    flowcharts={key for key,codec in derived.items() if codec=='Flowchart'}
    charts={key for key,codec in derived.items() if codec=='Predefined'}
    bodies={key for key,codec in derived.items() if codec=='Declaration'}
    if charts-set(predefined):
        raise ValueError('Missing verified dependent predefined stream')
    if derived and not predefined:
        raise ValueError('Missing verified extension predefined provider')
    relations,inventory,_,_=extension_resource_relations.prepare(binding,base,candidate,compiled,files,
        after,result['native_records'],result['record_outputs'],platform,objects=objects,
        verified_predefined=predefined,verified_flowcharts=set(result.get('verified_flowchart_streams',()))-flowcharts)
    form_links,_,_,_=extension_form_relations.prepare(binding,base,candidate,compiled,files,after,
        result['native_records']['changed'],result['record_outputs'],platform,objects=objects,rebound=forms)
    for key in forms:
        oid=binding.records[key]['object_id']
        if oid not in form_links:raise ValueError('Missing proof for rebound extension form')
        original=objects[oid][0][14]
        if native.metadata_relations(form_links[oid])!=native.metadata_relations(original):
            raise ValueError('Rebound form changed its source relations: '+oid)
        form_links[oid]=original
    relations.update(form_links)
    if predefined:
        if context is None:raise ValueError('Missing addressed predefined source context')
        if bodies:
            verify_rebound_bodies(binding,base,candidate,compiled,files,after,platform,context,bodies)
        proved=extension_resource_relations.verify_predefined_changes(binding,base,candidate,compiled,files,after,predefined,
            platform=platform,flowcharts=flowcharts,source_rows=context.rows,source_read=lambda keys:verified_records(context,keys),
            addressed_streams=set(result['native_records']['changed']+result['native_records']['added'])-bodies,
            verified_bodies=bodies)
        if proved!=flowcharts|charts:
            raise ValueError('Dependent extension streams differ from the verified native substitutions')
    return relations,inventory


@dataclass(frozen=True)
class SourceScope:
    """Verified native records and their unmodified CFE export."""
    base: Path
    image: extension_image.Image
    files: configuration_export.ExportFiles
    inventory: dict
    members: dict


@dataclass(frozen=True)
class ResourceFiles:
    """Whole input resources, distinct from what will be written."""
    declarations: set
    routes: dict
    linked: dict
    bindings: dict
    outputs: dict
    original: dict
    target: dict
    inferred: dict
    existing: set

    @property
    def relation_keys(self):
        # Predefined bindings and forms have independent source checks.
        return self.linked.keys()-self.keys_for('Predefined')-self.keys_for('ManagedForm')

    def paths(self,key):
        return {name for name,owner in self.bindings.items() if owner==key}

    def streams(self,paths):
        return {self.bindings[path] for path in paths}

    def keys_for(self,codec):
        return {key for key,route in self.routes.items() if route['codec']==codec}


@dataclass(frozen=True)
class WritePlan:
    """Verified native writes grouped by repository owner."""
    grouped: dict
    bodies: set
    relations: dict
    verified: dict
    modules: dict
    module_only: dict


def retain_form_files(context,scope,resources,platform):
    """Prove the source and preserve an omitted member of a managed form stream."""
    keys=resources.keys_for('ManagedForm')
    if not keys:return
    source=extension_form_relations.context(platform,scope.inventory,scope.members,context.objects,context.root)
    for key in keys:
        route=resources.routes[key]
        oid=route['owner_id']
        path=route['path']
        paths=resources.paths(key)
        if not native_streams.managed_form_files(paths):
            raise ValueError('Invalid extension form file set: '+key)
        descriptor=context.objects[oid][0]
        parent,_=extension_form_relations.verify_binding(source['_compiled_types'],descriptor,path,context.root)
        xml=resources.original[path].decode('utf-8-sig')
        extension_form_relations.named_value_bindings(xml,scope.members[key],source)
        extension_form_relations.verify_source_relations(oid,xml,source,parent,scope.members[key],
                                                        native.metadata_relations(descriptor[14]))
        for name in resources.outputs[key]:
            resources.target.setdefault(name,resources.original[name])


def verify_unchanged(scope,resources,keys,objects,platform):
    """A missing source provider can make a lossy export appear unchanged."""
    if not keys:return
    inventory,members=scope.inventory,scope.members
    index=compiled_graph.TypeIndex(inventory,members,platform,include_extension=True)
    for key in keys:
        route=resources.routes[key]
        oid=route['owner_id']
        owners=extension_resource_relations.verify(index,inventory[oid],members[oid],members[key],
                                                   resources.original[route['path']].decode('utf-8-sig'))
        if not owners<=native.metadata_relations(objects[oid][0][14]).keys():
            raise ValueError('Unverified unchanged extension resource dependencies: '+key)


def group_compiled(context,resources,changed,result,review):
    """Group all submitted or independently proved records into one write per owner."""
    existing=resources.existing
    derived={key:codec for key,codec in resources.inferred.items() if key not in changed}
    for codec,field in [('ManagedForm','rebound_form_records'),('Flowchart','rebound_flowchart_records'),
                        ('Predefined','rebound_predefined_records'),('Declaration','rebound_data_records')]:
        keys={key for key,kind in derived.items() if kind==codec}
        # A direct compiler substitution has no recovery marker. Both paths
        # must still match the exact native delta and pass verify_relations.
        if set(result.get(field,()))-keys:
            raise ValueError('Extension rebindings differ from the expected native consumers: '+codec)
        if keys:review[field]=sorted(keys)
    expected=dict(added=sorted(changed-existing),changed=sorted((changed&existing)|derived.keys()),removed=[])
    if result['native_records']!=expected:
        raise ValueError('Addressed extension changes differ from the selected whole streams')
    grouped=defaultdict(set,{key:set() for key in derived if key==context.owners[key]})
    for key in sorted(derived):
        oid=context.owners[key]
        if not resources.outputs[key] or resources.outputs[key]!=result['record_outputs'].get(key):
            raise ValueError('Rebound extension resource outputs differ from source: '+key)
        if key!=oid:grouped[oid].add(key)
    for key in changed:
        compiled_paths=set(result['record_outputs'].get(key,()))
        # With original_xml the compiler includes removed companion names as well.
        if compiled_paths!=resources.paths(key):
            raise ValueError('Incomplete compiled extension resource group: '+key)
        grouped[resources.routes[key]['owner_id']].add(key)
    review['changed_ids']=sorted(grouped)
    return grouped,derived


def read_submission(directory,snapshot,routes):
    """Read each input once, proving unique ownership, size limits and digest."""
    submitted=bind_files(routes,snapshot)
    target={}
    for path,row in snapshot.items():
        module=routes[submitted[path]]['codec']=='Module' or path.endswith(native_streams.FORM_MODULE_SUFFIX)
        if module and row['bytes']>resource_limits.get('module_bytes'):
            raise ValueError('Addressed BSL exceeds module_bytes')
        target[path]=(directory/path).read_bytes()
        if repository_cache.digest(target[path])!=row['sha256']:
            raise ValueError('Addressed extension inputs changed')
    return target


def bind_resources(context,scope,report,owners,routes,linked,target,inferred,platform):
    """Bind the submitted files and native exports to the same registered streams."""
    existing=routes.keys()&scope.members.keys()
    forms={key for key,route in routes.items() if route['codec']=='ManagedForm'}
    if forms-existing:
        raise ValueError('Addressed extension form requires its existing layout stream')
    outputs=extension_preparation.export_bindings(report,scope.files,existing|inferred.keys(),
                                                   source=scope.base,image=scope.image)
    original={path:scope.files[path] for key in existing for path in outputs[key]}
    bindings=bind_files(routes,original.keys()|target.keys())
    for key in existing:
        paths=outputs[key]
        if routes[key]['path'] not in paths or any(bindings[path]!=key for path in paths):
            raise ValueError('Wrong source extension resource outputs: '+key)
    resources=ResourceFiles(set(owners),routes,linked,bindings,outputs,original,target,inferred,existing)
    retain_form_files(context,scope,resources,platform)
    return resources


def select_writes(scope,effective,comparison,review):
    """Classify file differences before grouping by stream, preserving companion edits."""
    changed_files=set(review['changed_files']+review['deleted_files'])
    implicit=changed_files & extension_identity_projection.implicit_value_files(scope.files,effective,comparison)
    if implicit:
        review['implicit_value_files']=sorted(implicit)
    active=changed_files-implicit
    return active,implicit


def compile_writes(request,context,work,scope,resources,review):
    """Require the exact native delta and prove every direct and inferred relationship."""
    platform=request['platform']
    working,candidate,result,compiled=compile_scope(request,work,scope.base,scope.files,resources.original,resources.target)
    effective,comparison=extension_identity_projection.verified_target(
        scope.base,scope.image,scope.files,extension_export.extension_files(working),result,platform)
    active,implicit=select_writes(scope,effective,comparison,review)
    changed=resources.streams(active)
    linked=resources.linked
    if implicit:
        retained=(resources.streams(implicit)-changed)&resources.relation_keys
        verify_unchanged(scope,resources,retained,context.objects,platform)
    grouped,derived=group_compiled(context,resources,changed,result,review)
    relations={}
    verified=extension_preparation.verified_streams(result)
    if changed&linked.keys():
        if any(verified.get(key)!='Predefined' for key in changed&resources.keys_for('Predefined')):
            raise ValueError('Missing verified extension predefined stream')
        if any(codec=='Flowchart' and verified.get(key)!='Flowchart' for key,codec in derived.items()):
            raise ValueError('Missing verified rebound flowchart stream')
        relations,proofs=verify_relations(context.objects,scope.base,scope.image,candidate,compiled,scope.files,
                                         effective,result,platform,context=context,derived=derived)
        if {linked[key]['owner_id'] for key in changed&resources.relation_keys}-relations.keys():
            raise ValueError('Missing proof for linked extension resource')
        verified.update(proofs)
    bodies={oid for oid,codec in derived.items() if codec=='Declaration'}
    paths=resources.declarations|{scope.inventory[oid]['path'] for oid in bodies}
    declarations={path:scope.files[path] for path in paths}
    _,modules=extension_commit.changed_files({**declarations,**resources.original},{**declarations,**resources.target},
        result['native_records'],result['record_outputs'],resource_streams=verified,
        unchanged_source_streams=derived.keys()-bodies,rebound_bodies=bodies,projected_reference_files=implicit)
    if grouped.keys()-context.snapshot_descriptors.keys()-{context.oid}:
        raise ValueError('Missing descriptor for another extension resource owner')
    module_only={}
    for key in changed&resources.keys_for('ManagedForm'):
        route=resources.routes[key]
        if route['path'] not in active and route['owner_id'] not in relations:
            module=route['path'].removesuffix('.xml')+'/Module.bsl'
            module_only[key]=module,resources.target[module]
    return candidate,compiled,WritePlan(grouped,bodies,relations,verified,modules,module_only)


def build_contents(context,scope,candidate,compiled,plan,platform):
    """Produce one body and the proven packed stream updates per owner."""
    from crs_tools.changes.native_content import verify_module_only

    contents={}
    packed_bodies={}
    with extension_image.open_records(candidate,compiled) as records_after:
        for oid,keys in plan.grouped.items():
            saved=context.frames[oid].saved
            body=records_after[oid] if oid in plan.bodies else context.image[oid]
            packed_bodies[oid]=records_after.packed(oid) if oid in plan.bodies else context.frames[oid].data
            before={key:scope.members[key] for key in keys&scope.members.keys()}
            after={key:records_after[key] for key in keys}
            for key in keys&plan.module_only.keys():
                verify_module_only(before[key],after[key],*plan.module_only[key])
            extension_commit.verify_stream_group(oid,scope.inventory[oid]['kind'],saved[0],body,
                platform,before,after,plan.verified,plan.modules,checked_relations=oid in plan.relations,
                previous_body=context.image[oid])
            contents[oid]=native_content.compiled_stream_updates(copy.deepcopy(saved),saved,body,oid,after,
                packed_updates={key:records_after.packed(key) for key in keys},packed_versions=True,platform=platform)
            if oid in plan.relations:
                contents[oid].docs[0][14]=plan.relations[oid]
    return contents,packed_bodies


def load_scope(request,context,directory,snapshot,work):
    """Return None when the request belongs on another preparation route."""
    if repository_metadata.revision(context.frames[context.oid].saved[0])!='6':
        return None
    owners,_=object_resources.omitted_declarations(context,snapshot)
    if not owners:return None
    records={oid:dict(context.data['objects'][oid]['definition'],id=oid) for oid in owners.values()}
    routes=resource_routes(context,records,snapshot)
    if not routes or any(not any(object_resources.matches(row,path) for row in routes.values()) for path in snapshot):
        return None
    target=read_submission(directory,snapshot,routes)
    linked={key:row for key,row in routes.items() if linked_stream(row['kind'],row)}
    scope=scope_members(context,records,routes,request['platform'],linked,target)
    if scope is None:return None
    members,inferred=scope
    if context.oid not in {row['owner_id'] for row in routes.values()}:
        raise ValueError('Selected object is not an extension resource owner')
    base,image,files,report=export_scope(request,work,members,context.root)
    inventory=configuration_export.inventory(files.base,files=files,file_backed=True)[2]
    for path,oid in owners.items():
        if oid not in inventory or inventory[oid]['path']!=path or not extension_lifecycle.is_own(inventory[oid]):
            raise ValueError('Expected a registered own extension resource owner: '+path)
    source=SourceScope(base,image,files,inventory,members)
    resources=bind_resources(context,source,report,owners,routes,linked,target,inferred,request['platform'])
    return source,resources


def prepare(request,context,directory,snapshot,work):
    """Prepare a verified resource group from one pinned extension revision."""
    from crs_tools.build import addressed_content

    selected=load_scope(request,context,directory,snapshot,work)
    if selected is None:return None
    scope,resources=selected
    kind=context.data['objects'][context.oid]['definition']['kind']
    review=review_files(request,kind,resources.original,resources.target)
    review['compilation_context']=dict(body_ids=sorted(context.frames),
                                       stream_names=sorted(scope.members.keys()-context.frames.keys()))
    changed=resources.streams(review['changed_files']+review['deleted_files'])
    verify_unchanged(scope,resources,resources.relation_keys-changed,context.objects,request['platform'])
    if not review['has_changes']:
        return dict(has_changes=False,review=review,source_files=resources.original,target_files=resources.target)
    candidate,compiled,plan=compile_writes(request,context,work,scope,resources,review)
    contents,packed=build_contents(context,scope,candidate,compiled,plan,request['platform'])
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed extension inputs changed')
    return addressed_content.finalize(dict(request,_source_descriptors=context.snapshot_descriptors),
        contents,context.objects,{},resources.original,resources.target,review,context=context,packed_bodies=packed)
