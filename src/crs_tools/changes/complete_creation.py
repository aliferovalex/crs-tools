"""Compile selected new branches and install only verified native registrations."""

from collections import defaultdict
from uuid import uuid4

from crs_tools.changes import bootstrap_context
from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_image
from crs_tools.exports import configuration_export as export
from crs_tools.repository import metadata_context
from crs_tools.metadata import native_collections
from crs_tools.repository import cf_versions
from crs_tools.formats.native_metadata import ZERO


def compile_projection(compiler, before, platform, source, target, files, objects, new, *, removed=(), rebound=(),
                       rebound_streams=None, retired=frozenset(), withheld_files=(), external_functions=None,
                       finish_created=None, subsystem_content=None):
    from crs_tools.formats import cf_records
    from crs_tools.exports.export_snapshot import write_bootstrap_source
    from crs_tools.changes import external_form_creation

    rebound_streams=rebound_streams or {}
    existing_subsystems=subsystem_content.keys()-new if subsystem_content else set()
    rebound=set(rebound)|existing_subsystems
    external_forms = {
        key: route for key, route in rebound_streams.items()
        if key == route['owner_id'] + '.0'
        and (parent := target[route['owner_id']]['parent_id']) != ZERO
        and target[parent]['kind'] in external_form_creation.OWNERS
    }
    if external_forms:
        root,=(oid for oid,row in source.items() if row['kind']=='Configuration')
        updates,versions=external_form_creation.compile_existing_layouts(
            compiler,root,before[root],platform,external_forms,files,target,objects)
        revised=compiled_image.ImageEdits(before)
        for key,raw in updates.items():
            revised[key]=raw
        revised['versions']=cf_versions.version_bytes(cf_versions.versions(before['versions'])|versions)
        before=revised
        rebound_streams={key:route for key,route in rebound_streams.items() if key not in external_forms}
        if not (new or rebound or rebound_streams):
            return before,set()
    stream_owners={route['owner_id'] for route in rebound_streams.values()}
    data=bootstrap_context.complete_context(target,objects)
    submitted={name:files[name] for oid in new for name in target[oid]['files']}
    submitted.update((name,files[name]) for route in rebound_streams.values() for name in route['paths'])
    if subsystem_content:
        from crs_tools.changes import partial_subsystem_content

        submitted.update((row['path'],files[row['path']]) for row in subsystem_content.values())
        submitted=partial_subsystem_content.compiler_inputs(submitted,subsystem_content)
    inputs,context=bootstrap_context.build(data,compiler.work,new|existing_subsystems,submitted,
        owners=(rebound-existing_subsystems)|stream_owners,preserve_children=existing_subsystems,
        available_files=files,project_subsystems=True,platform=platform,
        source_declarations={oid:source[oid]['node'] for oid in existing_subsystems})
    external_ids={oid for oid,row in (external_functions or {}).items() if row['path'] in inputs}
    for oid in external_ids:
        path=external_functions[oid]['path']
        inputs[path]=bootstrap_context.without_external_functions(inputs[path])
    directory=compiler.work/'new-branches'
    candidate=directory.with_suffix('.cf')
    write_bootstrap_source(directory,{name:raw for name,raw in inputs.items() if name not in withheld_files})
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    scoped={oid:dict(target[oid]) for oid in context['object_ids']}
    result=compiled_image.ImageEdits(before)
    versions=cf_versions.versions(before['versions'])
    positions=export.positions(target)
    additions=defaultdict(dict)

    def existing_children(oid):
        return {key:kind for key,kind in metadata_context.children(objects[oid][0]) if key not in removed}

    with cf_records.open_compiler_image(candidate) as compiled:
        if finish_created is not None:compiled=finish_created(compiled,external_ids)
        if not new<=compiled.keys():raise ValueError('Scoped compiler omitted a new declaration')
        if set(rebound)-compiled.keys():raise ValueError('Scoped compiler omitted a declaration that requires rebinding')
        if rebound_streams.keys()-compiled.keys():raise ValueError('Scoped compiler omitted a stream that requires rebinding')
        index=compiled_graph.TypeIndex(scoped,compiled,platform)
        identities=set()
        for oid in sorted(new):
            facts=index.facts(oid)
            for identity in (oid,*facts.features):
                if identity in identities:raise ValueError('Ambiguous native ownership in the new branches')
                identities.add(identity)
            parent=facts.parent_id
            if oid not in index.facts(parent).children.get(facts.class_id,()):
                raise ValueError('Scoped compiler omitted a new owner registration: '+oid)
            if parent in source:additions[parent][oid]=facts.class_id
        names={name for name in compiled if name.split('.',1)[0] in identities}
        built_versions=cf_versions.versions(compiled['versions'])
        if names&(before.keys()|versions.keys()) or (names|set(rebound)|rebound_streams.keys())-built_versions.keys():
            raise ValueError('Invalid native records or versions for new objects')
        for name in names:
            result[name]=compiled[name]
            versions[name]=built_versions[name]
        for oid in sorted(rebound):
            index.facts(oid)
            kind=target[oid]['kind']
            body=compiled[oid]
            if oid in additions:
                body=native_collections.project_members(body,oid,kind,platform,source)
            result[oid],_=native_collections.preserve(before[oid],body,oid,kind,platform,existing_children(oid))
            versions[oid]=built_versions[oid]
        install_rebound_streams(index,compiled,result,versions,built_versions,rebound_streams,retired)
    for parent,members in sorted(additions.items()):
        expected=existing_children(parent)
        orders={cls:sorted((oid for oid,kind in (expected|members).items() if kind==cls),key=positions.__getitem__)
                for cls in set(members.values())}
        result[parent]=native_collections.replace_members(
            result[parent],parent,source[parent]['kind'],platform,expected,orders,members)
        versions[parent]=str(uuid4())
    result['versions']=cf_versions.version_bytes(versions)
    return result,set(additions)


def install_rebound_streams(index, compiled, image, versions, built_versions, streams, retired):
    if not streams:return
    from crs_tools.changes.external_dependencies import stream_references
    from crs_tools.metadata.native_asset_owners import assets

    owners=assets(index)
    for key,row in sorted(streams.items()):
        owner=row['owner_id']
        index.facts(owner)
        raw=compiled[key]
        kind=index.inventory[owner]['kind']
        found=stream_references(kind,owner,compiled[owner],{key:raw},owners,partial=True)
        if found & retired:
            raise ValueError('Compiled stream still references a retired identity: '+key)
        image[key]=raw
        versions[key]=built_versions[key]
