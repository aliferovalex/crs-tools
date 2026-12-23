"""Addressed whole-file preparation; the native snapshot is the local basis.

Ordinary edits use a selected CF fragment. Inline structure/reference edits use
an addressed declaration closure and stock base-free bootstrap. ibcmd owns every
application conversion; selected export validates whole files. No complete
configuration CF, cache, capture or transport is used here.
"""

from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET
import copy
import tempfile

from crs_tools.build import ibcmd_backend, partial_records, addressed_content, object_lifecycle
from crs_tools.cache import repository_cache
from crs_tools.changes import (
    calculation_register_search,
    compiled_metadata,
    external_dependencies,
    native_content,
    object_changes,
    partial_form_files,
    xml_compare,
)
from crs_tools.exports import (
    configuration_export as export,
    object_view_context,
    object_xml_changes,
    partial_baseline,
)
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import (
    compiled_graph,
    metadata_identifiers,
    native_asset_owners,
    native_identity,
    native_streams,
)
from crs_tools.repository import repository_metadata
from crs_tools.runtime import platform_profiles, resource_limits as limits


def prepare(request,*,fetcher=None):
    platform=request['platform']
    if not platform_profiles.legacy(platform):raise ValueError('Addressed preparation requires legacy profile')
    supplied=request['sources']
    donor=Path(request['form_cf']).resolve() if request.get('_scoped_form_donor') else None
    donor_stamp=partial_records.stamp(donor) if donor is not None else None
    if ((request.get('form_cf') and donor is None) or request.get('resource_cf') or 'inventory' in supplied
            or (not request['sources']['snapshots'] and request['sources'].get('context'))):
        return object_lifecycle.prepare(request,fetcher=fetcher)
    packed={}
    oid,saved,before,metadata=addressed_content.source(request,complete=False,packed=packed);m=saved[0];kind=metadata_identifiers.class_labels().get(native.val(m[2]))
    if kind is None:raise ValueError('Unsupported addressed object class')
    executable=Path(request['executable']);directory=Path(request['directory'])
    snapshot=partial_baseline.scan(directory)
    target={name:(directory/name).read_bytes() for name in snapshot}
    if any(repository_cache.digest(raw)!=snapshot[name]['sha256'] for name,raw in target.items()):raise ValueError('Addressed input changed while reading')
    definitions=[];definition_paths={}
    for name,raw in target.items():
        if xml_compare.xml_source_file(name):
            xml_compare.document(raw.decode('utf-8-sig'))
            root=ET.fromstring(raw)
            if root.tag==export.Q+'MetaDataObject':
                definitions.extend(root)
                for node in root:definition_paths[node.get('uuid')]=name
    if repository_metadata.revision(m)=='6' and (native_streams.template_files(target) or native_streams.xdto_schema_files(target)):
        codec=object_xml_changes.adopted_resource_codec(kind,oid,before[oid])
        if codec:
            return prepare_adopted_resource(request,oid,saved,before,packed,target,snapshot,codec)
    stored_change=False
    owner_node=next((node for node in definitions if node.get('uuid')==oid),None)
    if owner_node is not None and kind!='Configuration':
        groups=object_view_context.plan(before[oid],oid,kind,platform)['collections']
        names=supplied.get('descriptions',{})
        if any(key not in names for row in groups for key in row['ids']):raise ValueError('Addressed stored child names are incomplete')
        prior={row['tag']:[names[key]['name'] for key in row['ids']] for row in groups}
        from crs_tools.metadata import metadata_structure
        tags={row['xml_name'] for row in metadata_structure.profile(owner_node.tag.removeprefix(export.Q))['collections'] if row['storage']=='stored_name'}
        children=owner_node.find(export.Q+'ChildObjects')
        current={tag:[node.text for node in (() if children is None else children) if node.tag==export.Q+tag] for tag in tags}
        stored_change={tag:values for tag,values in prior.items() if values}!={tag:values for tag,values in current.items() if values}
    resource_change=False
    if owner_node is not None:
        from crs_tools.changes import object_resources
        routes=object_resources.routes({oid:dict(id=oid,kind=owner_node.tag.removeprefix(export.Q),path=definition_paths[oid],node=owner_node)})
        resource_change=any(row['codec'] not in ('Module','ManagedForm','CommandInterface') and any(object_resources.matches(row,name) for name in target)
            for row in routes.values())
    # A calculation register needs the registered calculation plan to render its declaration.
    contextual_declaration=supplied.get('context') and (
        kind=='CommonAttribute' or (kind=='CalculationRegister' and owner_node is not None))
    form_files=(not definitions and kind.endswith('Form') and (donor is not None or repository_metadata.revision(m)=='6')
                and native_streams.managed_form_files(target,allow_module_only=donor is None))
    if donor is not None and not form_files:raise ValueError('Scoped form_cf requires one retained managed form')
    standalone=not definitions and not form_files and any(native_streams.standalone_input(name) for name in target)
    if kind=='Configuration' or contextual_declaration or len(definitions)>1 or stored_change or resource_change or standalone:
        return object_lifecycle.prepare(request,fetcher=fetcher)
    render_options=dict(verify_form_owner=True)
    if donor is not None:
        selected={oid+suffix for suffix,route in native_streams.routes(kind).items()
                  if route['codec']=='ManagedForm' and oid+suffix in before}
        if len(selected)!=1:raise ValueError('Selected form has no unique managed stream')
        render_options['selected_assets']=selected
    elif set(before)!={oid,*repository_metadata.stream_versions(m)}:
        raise ValueError('Addressed source streams are incomplete')
    with tempfile.TemporaryDirectory(prefix='crs-object-commit-') as temporary:
        work=Path(temporary)
        original=object_xml_changes.owned_files(object_xml_changes.export(executable,platform,supplied,oid,work/'before',**render_options),oid)
        definitions=[name for name,raw in original.items() if xml_compare.xml_source_file(name) and ET.fromstring(raw).tag==export.Q+'MetaDataObject'
                     and any(node.get('uuid')==oid for node in ET.fromstring(raw))]
        if len(definitions)!=1:raise ValueError('Selected metadata definition is ambiguous')
        definition=definitions[0];node=partial_baseline.metadata_xml(original[definition],oid)
        if kind.endswith('Form') and node.findtext(export.Q+'Properties/'+export.Q+'FormType')!='Managed':
            raise ValueError('Only managed forms are supported for addressed preparation')
        xml_kind=node.tag.removeprefix(export.Q)
        assets=native_asset_owners.asset_owners({oid:dict(id=oid,kind=xml_kind,path=definition,node=node)})
        body_docs=native.Parser(before[oid].decode('utf-8-sig')).documents()
        native_identity.common_identity(body_docs,oid,native.val(m[9]))
        if set(compiled_graph.features(dict(id=oid,node=node)))!={native.val(value) for value in m[13][1:]}:
            raise ValueError('Addressed source feature declarations differ from snapshot')
        collections=object_view_context.plan(before[oid],oid,kind,platform)['collections']
        descriptions=supplied.get('descriptions',{});links=native.metadata_relations(m[14])
        for group in collections:
            for child in group['ids']:
                row=descriptions.get(child)
                if row is None or (row['class_id'],row['parent_id'])!=(group['class_id'],oid) or links.get(child)!=1:
                    raise ValueError('Addressed stored child identity/graph is not verified')
        bindings={definition:oid};options={definition:'--common-module-xml' if kind=='CommonModule' else '--metadata-xml'}
        roles=native_streams.roles(kind,oid,set(before)-{oid},assets)
        for key,role in roles.items():
            owner,suffix=key.split('.',1);row=assets[owner];route=native_streams.routes(row['kind']).get('.'+suffix)
            if route is None:continue
            prefix=PurePosixPath(row['path']).with_suffix('');name=str(prefix/route['path'])
            if role=='module':bindings[name]=key;options[name]='--module'
            elif role=='managed-form':
                bindings[name]=key;options[name]='--form-xml'
                module=str(PurePosixPath(name).with_suffix('')/'Module.bsl');bindings[module]=key;options[module]='form-module'
            elif role=='command-interface':bindings[name]=key;options[name]='--command-interface'
        optional={name for name,option in options.items() if option=='form-module'}
        omitted=set()
        if form_files:
            if any(options.get(name) not in ('--form-xml','form-module') for name in target):
                raise ValueError('Submitted files do not belong to the selected managed form')
            if donor is not None:omitted=(optional & original.keys())-target.keys()
            target={**original,**target}
            target.update(dict.fromkeys(omitted,b''))
        if (set(target)^set(original))-optional:
            recognized={name for name in set(target)|set(original) for row in (routes.values() if owner_node is not None else ())
                if object_resources.matches(row,name)}
            if owner_node is None or ((set(target)^set(original))-optional)-recognized:
                raise ValueError('Addressed target must contain the whole selected object export')
            return object_lifecycle.prepare(request,fetcher=fetcher)
        for name in optional & (original.keys()|target.keys()):
            original.setdefault(name,b'');target.setdefault(name,b'')
        record=dict(id=oid,kind=xml_kind,path=definition,name=native.val(m[9]))
        changed=[name for name in sorted(target) if not xml_compare.file_equal(name,original.get(name),target[name])
                 and not (xml_kind=='CalculationRegister' and name==definition and calculation_register_search.verified_alias(
                     name,original[name],target[name],before[oid],platform,oid,record['name']))]
        review=dict(schema=1,object_id=oid,kind=kind,repository_version=supplied['repository_version'],source_version=addressed_content.description_version(m),
                    has_changes=bool(changed),captured=False,committed=False,complete_cf_required=False,
                    changed_files=[name for name in changed if name not in omitted],
                    diff=''.join(object_changes.text_diff(original[name].decode('utf-8-sig'),target[name].decode('utf-8-sig'),name) for name in changed))
        if omitted:review['deleted_files']=sorted(omitted & set(changed))
        if not changed:
            if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed target files changed during preparation')
            return dict(has_changes=False,review=review,source_files=original,target_files=target)
        from crs_tools.changes import xml_metadata_references
        if any(name!=definition and xml_compare.xml_source_file(name) and
                xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(target[name].decode('utf-8-sig'))
                for name in changed):
            if form_files and donor is None:raise ValueError('Addressed revision-6 form changes require unchanged references')
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if set(changed)-options.keys():
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if any(len(target[name])>limits.get('module_bytes') for name in changed if options[name] in ('--module','form-module')):
            raise ValueError('Addressed BSL exceeds module_bytes')
        form_changes=[name for name in changed if options[name]=='--form-xml']
        after=None
        root_id=root_body=None
        if form_files:
            scoped=object_xml_changes.snapshot_rows(supplied['snapshots'],oid,declaration_only=donor is not None)
            root_id,=(key for key,docs in scoped['objects'].items() if native.val(docs[0][3])==native.ZERO)
            root_body=scoped['image'][root_id]
        if donor is not None:
            path,=(name for name in target if options.get(name)=='--form-xml')
            stream=bindings[path]
            module=str(PurePosixPath(path).with_suffix('')/'Module.bsl')
            route=dict(owner_id=oid,kind=xml_kind,path=path,module=module)
            verified=read_scoped_form_donor(donor,scoped,stream,route,target,original,platform)
            after={**before,**verified}
            review['supplied_form_records']=sorted(verified)
        if form_changes and after is None:
            from crs_tools.changes import form_conditional_appearance

            if any(form_conditional_appearance.xml_uses_style_colors(xml)
                   for name in form_changes for xml in (original[name],target[name])):
                if form_files:raise ValueError('Addressed revision-6 form needs a verified style context')
                return object_lifecycle.prepare(request,fetcher=fetcher)
        if len(changed)==1 and form_changes and after is None:
            name,=form_changes
            key=bindings[name]
            compiled=form_conditional_appearance.edit_rules(before[key],original[name],target[name])
            if compiled is not None:
                after={**before,key:compiled}
        bootstrap=False
        if form_changes and after is None:
            from crs_tools.changes import form_layout_properties

            bootstrap=any(
                form_layout_properties.has_explicit_native(before[bindings[name]])
                or form_layout_properties.explicit_properties(target[name])
                or (form_conditional_appearance.projection_needed(original[name],target[name])
                    and form_conditional_appearance.prepare_layout_change(
                        name,before[bindings[name]],original[name],target[name]) is not None)
                for name in form_changes)
        if definition in changed:
            a=ET.fromstring(original[definition])[0];b=ET.fromstring(target[definition])[0]
            edits=compiled_metadata.inline_changes(a,b)
            from crs_tools.exports import characteristic_type_fill_export
            from crs_tools.exports.owner_declaration_export import needs_whole_owner
            from crs_tools.exports.legacy_exchange_plan_export import legacy_header
            from crs_tools.compiler import owner_type_links
            from crs_tools.changes import xml_metadata_references
            bootstrap=(bootstrap or any(edits.values()) or needs_whole_owner(a) or needs_whole_owner(b)
                       or (kind=='ExchangePlan' and legacy_header(body_docs[0]) is not None)
                       or (xml_kind==characteristic_type_fill_export.KIND and
                           characteristic_type_fill_export.fill_changed(original[definition],target[definition]))
                       or owner_type_links.changed(a,b)
                       or xml_metadata_references.read(original[definition].decode('utf-8-sig'))
                       !=xml_metadata_references.read(target[definition].decode('utf-8-sig')))
        if form_files and form_changes and after is None:
            path,=form_changes
            stream=bindings[path]
            module=str(PurePosixPath(path).with_suffix('')/'Module.bsl')
            route=dict(owner_id=oid,kind=kind,path=path,module=module)
            after=bootstrap_addressed_form(request,work,root_id,root_body,route,stream,saved,before,original,target)
        if bootstrap and after is None:
            if form_files:raise ValueError('Compiler cannot verify the addressed revision-6 form layout')
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if after is None:
            try:
                after=addressed_content.overlay(request,platform,oid,{oid:saved},before,original,target,bindings,options,changed,executable,supplied,work)
            except ibcmd_backend.CompilationRejected as error:
                from crs_tools.changes import form_conditional_appearance
                from crs_tools.exports.legacy_form_visual_export import project

                keys={bindings[name] for name in form_changes}
                rule_rejected=form_conditional_appearance.is_cf_overlay_rejection(error)
                if ('overlay_failed' not in error.codes
                        or not any(key in str(error) and (project(before[key]) is not None
                            or rule_rejected and form_conditional_appearance.has_verified_rules(before[key])) for key in keys)):
                    raise
                if form_files:raise
                if partial_baseline.scan(directory)!=snapshot:
                    raise ValueError('Addressed target files changed during compilation')

                return object_lifecycle.prepare(request,fetcher=fetcher)
        if form_files:
            from crs_tools.metadata.forms import native_form_reader

            managed,=(key for key,role in roles.items() if role=='managed-form')
            old_layout,new_layout=(native_form_reader.adopted_layout(image[managed]) for image in (before,after))
            old_base=old_layout[1] if old_layout is not None else None
            new_base=new_layout[1] if new_layout is not None else None
            if old_base!=new_base:raise ValueError('Addressed form files changed the inherited native layout')
        if compiled_metadata.guid_counts(native.Parser(before[oid].decode('utf-8-sig')).documents())!=compiled_metadata.guid_counts(native.Parser(after[oid].decode('utf-8-sig')).documents()):
            raise ValueError('Addressed native reference changes require dependency reconciliation')
        old_refs=external_dependencies.stream_references(kind,oid,before[oid],{key:before[key] for key in roles},assets)
        new_refs=external_dependencies.stream_references(kind,oid,after[oid],{key:after[key] for key in roles},assets)
        if old_refs!=new_refs:
            if form_files:raise ValueError('Compiled stream changed native references in the addressed form')
            return object_lifecycle.prepare(request,fetcher=fetcher)
        overrides={key:after[key] for key in before if donor is None or key==oid or key in selected}
        rendered=object_xml_changes.owned_files(object_xml_changes.export(executable,platform,supplied,oid,work/'after',overrides=overrides,**render_options),oid)
        for name in optional:
            if name in target:rendered.setdefault(name,b'')
        differences=sorted(name for name in rendered.keys()|target.keys() if not addressed_content.matches_addressed_export(
            name,target.get(name),rendered.get(name),record,after[oid],platform,changed=name in changed))
        if differences:
            # The stock processor overlay can retain a previous tabular FillValue.
            processor_declaration = kind == 'DataProcessor' and differences == [definition] and definition in changed
            if not form_files and (processor_declaration or all(name in changed and options.get(name)=='--form-xml' for name in differences)):
                if partial_baseline.scan(directory)!=snapshot:
                    raise ValueError('Addressed target files changed during compilation')

                return object_lifecycle.prepare(request,fetcher=fetcher)
            raise ValueError('Addressed compiler reverse export differs from whole target files: '+', '.join(differences))
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed target files changed during compilation')
    if donor is not None:
        if partial_records.stamp(donor)!=donor_stamp:raise ValueError('form_cf changed during addressed compilation')
        target={name:raw for name,raw in target.items() if name not in omitted}
    entry=addressed_content.compiled_content(oid,saved,before,after,collections,platform=platform)
    if form_files:
        from crs_tools.metadata import native_configuration_reader

        if before[oid]!=after[oid]:raise ValueError('Addressed form files changed the owner body')
        version_code=native_configuration_reader.configuration_version(
            native.Parser(root_body.decode('utf-8-sig')).documents(),root_id,platform)
        result=addressed_content.finalize(request,{oid:entry},{oid:saved},after,original,target,review,packed_bodies=packed)
        return dict(result,version_code=version_code,version_code_resolved=True)
    return addressed_content.finalize(request,{oid:entry},{oid:saved},after,original,target,review)


def prepare_adopted_resource(request,oid,saved,before,packed,submitted,snapshot,codec):
    """Compile one retained resource using its pinned extension context."""
    from crs_tools.build import addressed_extension_resources as scoped_resources
    from crs_tools.changes import extension_image
    from crs_tools.exports import extension_export
    from crs_tools.changes import extension_properties
    from crs_tools.changes import extension_property_states
    from crs_tools.changes import extension_resource_relations
    from crs_tools.metadata import native_configuration_reader
    from crs_tools.changes import object_resources
    from crs_tools.changes import opaque_templates

    supplied=request['sources']
    platform=request['platform']
    scoped=object_xml_changes.snapshot_rows(supplied['snapshots'],oid)
    objects=scoped['objects']
    frames={key:docs[0] for key,docs in objects.items()}
    image=scoped['image']
    root,projected=object_xml_changes.stored_extension_scope(image,frames,oid,platform)
    path=object_xml_changes.metadata_path(frames,oid)
    kind=native_streams.family(metadata_identifiers.class_labels()[native.val(saved[0][2])])
    name=native.val(saved[0][9])
    if codec=='Template':
        bound=opaque_templates.native_route(oid,kind,name,path,before[oid])
        if bound is None:
            raise ValueError('Unsupported addressed adopted template representation')
        key,route=bound
    else:
        routes=object_resources.routes({oid:dict(id=oid,kind=kind,path=path)},codecs={codec})
        (key,route),=routes.items()
    selected_assets={file for file in submitted if object_resources.matches(route,file)}
    if submitted.keys()-{path}-selected_assets or selected_assets and route['path'] not in selected_assets:
        raise ValueError('Addressed adopted resource requires its whole file and matching declaration')
    if codec=='RawBinary' and not selected_assets:
        raise ValueError('Addressed adopted XDTO requires the complete schema file')

    with tempfile.TemporaryDirectory(prefix='crs-addressed-extension-') as temporary:
        work=Path(temporary)
        base,source_image,files,_=scoped_resources.export_scope(request,work,{**image,**projected},root)
        original={name:files[name] for name in files if name==path or object_resources.matches(route,name)}
        if codec=='Template':
            node=partial_baseline.metadata_xml(submitted.get(path,original[path]),oid)
            override='Template' in extension_property_states.state_nodes(node,kind).values()
        else:
            override=False
            if path in submitted and not xml_compare.file_equal(path,original[path],submitted[path]):
                raise ValueError('Addressed XDTO schema requires an unchanged declaration')
            descriptor_streams=dict(repository_metadata.stream_values(saved[0][11]))
            if set(descriptor_streams)!=(image.keys()&{key}):
                raise ValueError('Addressed XDTO schema inventory differs from the native descriptor')
            extension_property_states.verified_xdto_state(original[path],before[oid],oid,name,kind,key in image)
        retained=original if not selected_assets and override else {path:original[path]}
        target={**retained,**submitted}
        root_documents=native.Parser(image[root].decode('utf-8-sig')).documents()
        if route.get('template_type') in extension_resource_relations.STRUCTURED_TEMPLATES and route['path'] in target:
            verify_template_style_context(route['path'],original,target,files,root_documents,root,platform,
                                          supplied.get('descriptions',{}))
        review=scoped_resources.review_files(request,kind,original,target)
        if not review['has_changes']:
            return dict(has_changes=False,review=review,source_files=original,target_files=target)
        working,candidate,result,after_image=scoped_resources.compile_scope(request,work,base,files,original,target)
        changes=result['native_records']
        if (set(changes['added'])|set(changes['removed'])|set(changes['changed']))-{oid,key}:
            raise ValueError('Addressed extension compiler changed records outside the selected resource')
        if not any(changes.values()):
            raise ValueError('Addressed extension resource changes did not produce native records')
        relations={}
        if codec=='Template':
            relations,_=scoped_resources.verify_relations(objects,base,source_image,candidate,after_image,
                                                         files,extension_export.extension_files(working),result,platform)
        elif result.get('verified_xdto_streams')!=[key]:
            raise ValueError('Addressed XDTO schema lacks a complete stream proof')
        with extension_image.open_records(candidate,after_image) as compiled:
            after={name:compiled[name] for name in {oid,key}&compiled.keys()}
            if after[oid]!=before[oid]:
                presence=(key in before,key in after)
                extension_properties.verify(original[path],target[path],before[oid],after[oid],oid,name,kind,platform,
                    package_presence=presence if codec=='RawBinary' and presence[0]!=presence[1] else None)
            updates={key:after.get(key)} if before.get(key)!=after.get(key) else {}
            packed_updates={key:compiled.packed(key)} if updates.get(key) is not None else {}
        entry=native_content.compiled_stream_updates(copy.deepcopy(saved),saved,after[oid],oid,updates,
            packed_versions=True,packed_updates=packed_updates,platform=platform)
        if oid in relations:
            entry.docs[0][14]=relations[oid]
        if partial_baseline.scan(request['directory'])!=snapshot:
            raise ValueError('Addressed extension resource input changed during preparation')
        packet=addressed_content.finalize(request,{oid:entry},objects if relations else {oid:saved},after,original,target,review,
                        packed_bodies=packed if after[oid]==before[oid] else None)
        version=native_configuration_reader.configuration_version(root_documents,root,platform)
        return dict(packet,version_code=version,version_code_resolved=True)


def verify_template_style_context(path, original, target, files, documents, root, platform, descriptions):
    """Do not resolve a new style name as a platform constant in an open scope."""
    from crs_tools.metadata import native_configuration_reader
    from crs_tools.changes import xml_metadata_references

    style_class=metadata_identifiers.class_id('StyleItem')
    styles=native_configuration_reader.stored_collections(documents,root,platform,include_extension=True).get(style_class,())
    if not styles:
        return
    inventory=export.inventory(files.base,files=files,file_backed=True)[2]
    if set(styles)<=inventory.keys():
        return
    left,right=(xml_metadata_references.read(side[path].decode('utf-8-sig'))[0] if path in side else set()
                for side in (original,target))
    available={'StyleItem.'+inventory[oid]['name'] for oid in set(styles)&inventory.keys()}
    unknown={name for name,kind in right-left if kind=='OptionalStyleItemReference' and name not in available}
    omitted=set(styles)-inventory.keys()
    checked={oid:'StyleItem.'+row['name'] for oid in omitted&descriptions.keys()
             if (row:=descriptions[oid])['class_id']==style_class and row['parent_id']==root}
    if unknown and (checked.keys()!=omitted or unknown.intersection(checked.values())):
        raise ValueError('Addressed template needs a verified declaration for the new style name')


def read_scoped_form_donor(donor,scoped,stream,route,target,original,platform):
    """Bind the donor stream to the repository declaration and owner collection."""
    oid=route['owner_id']
    frames={key:docs[0] for key,docs in scoped['objects'].items()}
    before=scoped['image']
    parent=object_xml_changes.stored_parent(before,frames,oid,platform)
    objects={key:dict(class_id=native.val(frames[key][2]),parent_id=native.val(frames[key][3])) for key in (oid,parent)}
    streams,_=partial_form_files.read_registered_form_streams(donor,dict(objects=objects),{stream:route},target,platform,
        lambda names:{name:before[name] for name in names},original.__getitem__,require_donor_root=False)
    return streams


def bootstrap_addressed_form(request,work,root,root_body,route,stream,saved,before,original,target):
    """Use a scoped stock build when the original whole form is reversible."""
    from crs_tools.changes import module_commit

    layout,module,oid=(route[key] for key in ('path','module','owner_id'))
    _,references=partial_form_files.layout_dependencies(original[layout],target[layout])
    if any(references):return None
    work=work/'addressed-form';work.mkdir()
    base=work/'base.cf'
    cf_records.write_fragment(base,addressed_content.fragment_records({oid:saved},before))
    data=dict(root_id=root,objects={root:dict(parent_id=native.ZERO)})
    options=dict(backend='ibcmd',executable=request['executable'],base_cf=str(base))
    platform=request['platform'];original_module=original.get(module,b'');target_module=target.get(module,b'')
    with ibcmd_backend.Compiler(dict(compiler=options,compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
        built=partial_form_files.bootstrap_layout(compiler,work,data,work,root_body,platform,stream,route,
            before[stream],original[layout],target[layout],original_module,include_extension=True)
        if built is None:return None
        updated=built[stream]
        if not xml_compare.file_equal(module,original_module,target_module):
            updated=module_commit.edit_embedded_form(compiler,stream,module,before[stream],updated,
                original_module,target_module,platform)
    return {**before,stream:updated}
