"""Addressed whole-file preparation; the native snapshot is the local basis.

Ordinary edits use a selected CF fragment. Inline structure/reference edits use
an addressed declaration closure and stock base-free bootstrap. ibcmd owns every
application conversion; selected export validates whole files. No complete
configuration CF, cache, capture or transport is used here.
"""
import base64,copy,tempfile,uuid
from collections import defaultdict
from pathlib import Path,PurePosixPath
from xml.etree import ElementTree as ET

import compiled_graph,compiled_metadata,configuration_commit,configuration_export as export
import calculation_register_search
import external_data,external_dependencies,cf_records, ibcmd_backend,metadata_context,metadata_identifiers
import native_content,native_metadata as native,native_object_reader,native_streams
import object_changes,object_xml_changes,packet_builder as packets,partial_baseline
import object_view_context
import partial_form_files
import partial_compilation,platform_profiles,repository_cache,repository_metadata,resource_limits as limits
import serialization_context as contexts,xml_compare,xml_qnames


def source(request,*,complete=True,packed=None):
    oid=str(uuid.UUID(request['object_id']));supplied=request['sources']
    if type(request.get('expected_version')) is not int or request['expected_version']<1:raise ValueError('Invalid addressed expected_version')
    if supplied.get('context_unavailable'):raise ValueError('Addressed source context is unavailable')
    metadata={};images={};saved=None
    for encoded in supplied['snapshots']:
        storage=native.decode_storage(encoded);native.validate_storage(storage)
        raw,_=native.read_record(storage,12);docs=native.Parser(raw.decode('utf-8-sig')).documents();key=native.val(docs[0][1])
        if key in metadata:raise ValueError('Duplicate addressed source snapshot')
        row=external_data.extract_many(storage,{key},partial_externals=not complete or key!=oid)[key]
        metadata[key]=docs
        if key==oid:
            body=base64.b64decode(row['data'],validate=True)
            saved=docs;images[oid]=native.inflate(body)
            if packed is not None:packed[oid]=body
            for stream in row['externals']:images[stream['name']]=native.inflate(base64.b64decode(stream['data'],validate=True))
    if saved is None:raise ValueError('Selected source snapshot is absent')
    m=saved[0];description=supplied['description']
    if (description['id'],description['class_id'],description['parent_id'],description['name'],description['version'])!=(oid,native.val(m[2]),native.val(m[3]),native.val(m[9]),int(native.val(m[5]))):
        raise ValueError('Addressed source descriptor differs from snapshot')
    if description.get('owner_id',native.val(m[4]))!=native.val(m[4]):
        raise ValueError('Addressed source owner differs from snapshot')
    if description['deleted'] or description['version']!=request['expected_version']:raise ValueError('Addressed source version changed')
    for field,slot in (('original',7),('local',8)):
        try:
            if field in description and description[field] is None:raise ValueError('Null source version')
            packets.descriptor_version(m,slot,description.get(field))
        except ValueError:
            raise ValueError('Addressed source '+field+' version differs from snapshot') from None
    uuid.UUID(supplied['repository_version']);uuid.UUID(supplied['repository_id'])
    return oid,saved,images,metadata


def prepare(request,*,fetcher=None):
    platform=request['platform']
    if not platform_profiles.legacy(platform):raise ValueError('Addressed preparation requires legacy profile')
    supplied=request['sources']
    donor=Path(request['form_cf']).resolve() if request.get('_scoped_form_donor') else None
    donor_stamp=partial_compilation.stamp(donor) if donor is not None else None
    if ((request.get('form_cf') and donor is None) or request.get('resource_cf') or 'inventory' in supplied
            or (not request['sources']['snapshots'] and request['sources'].get('context'))):
        import object_lifecycle
        return object_lifecycle.prepare(request,fetcher=fetcher)
    packed={}
    oid,saved,before,metadata=source(request,complete=False,packed=packed);m=saved[0];kind=metadata_identifiers.class_labels().get(native.val(m[2]))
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
        import metadata_structure
        tags={row['xml_name'] for row in metadata_structure.profile(owner_node.tag.removeprefix(export.Q))['collections'] if row['storage']=='stored_name'}
        children=owner_node.find(export.Q+'ChildObjects')
        current={tag:[node.text for node in (() if children is None else children) if node.tag==export.Q+tag] for tag in tags}
        stored_change={tag:values for tag,values in prior.items() if values}!={tag:values for tag,values in current.items() if values}
    resource_change=False
    if owner_node is not None:
        import object_resources
        routes=object_resources.routes({oid:dict(id=oid,kind=owner_node.tag.removeprefix(export.Q),path=definition_paths[oid],node=owner_node)})
        resource_change=any(row['codec'] not in ('Module','ManagedForm','CommandInterface') and any(object_resources.matches(row,name) for name in target)
            for row in routes.values())
    common_attribute=kind=='CommonAttribute' and supplied.get('context')
    form_files=(not definitions and kind.endswith('Form') and (donor is not None or repository_metadata.revision(m)=='6')
                and native_streams.managed_form_files(target,allow_module_only=donor is None))
    if donor is not None and not form_files:raise ValueError('Scoped form_cf requires one retained managed form')
    standalone=not definitions and not form_files and any(native_streams.standalone_input(name) for name in target)
    if kind=='Configuration' or common_attribute or len(definitions)>1 or stored_change or resource_change or standalone:
        import object_lifecycle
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
        assets=native_streams.asset_owners({oid:dict(id=oid,kind=xml_kind,path=definition,node=node)})
        body_docs=native.Parser(before[oid].decode('utf-8-sig')).documents()
        compiled_graph.common_identity(body_docs,oid,native.val(m[9]))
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
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        for name in optional & (original.keys()|target.keys()):
            original.setdefault(name,b'');target.setdefault(name,b'')
        record=dict(id=oid,kind=xml_kind,path=definition,name=native.val(m[9]))
        changed=[name for name in sorted(target) if not xml_compare.file_equal(name,original.get(name),target[name])
                 and not (xml_kind=='CalculationRegister' and name==definition and calculation_register_search.verified_alias(
                     name,original[name],target[name],before[oid],platform,oid,record['name']))]
        review=dict(schema=1,object_id=oid,kind=kind,repository_version=supplied['repository_version'],source_version=description_version(m),
                    has_changes=bool(changed),captured=False,committed=False,complete_cf_required=False,
                    changed_files=[name for name in changed if name not in omitted],
                    diff=''.join(object_changes.text_diff(original[name].decode('utf-8-sig'),target[name].decode('utf-8-sig'),name) for name in changed))
        if omitted:review['deleted_files']=sorted(omitted & set(changed))
        if not changed:
            if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed target files changed during preparation')
            return dict(has_changes=False,review=review,source_files=original,target_files=target)
        import xml_metadata_references
        if any(name!=definition and xml_compare.xml_source_file(name) and
                xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(target[name].decode('utf-8-sig'))
                for name in changed):
            if form_files and donor is None:raise ValueError('Addressed revision-6 form changes require unchanged references')
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if set(changed)-options.keys():
            import object_lifecycle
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
            import form_conditional_appearance

            if any(form_conditional_appearance.xml_uses_style_colors(xml)
                   for name in form_changes for xml in (original[name],target[name])):
                if form_files:raise ValueError('Addressed revision-6 form needs a verified style context')
                import object_lifecycle
                return object_lifecycle.prepare(request,fetcher=fetcher)
        if len(changed)==1 and form_changes and after is None:
            name,=form_changes
            key=bindings[name]
            compiled=form_conditional_appearance.edit_rules(before[key],original[name],target[name])
            if compiled is not None:
                after={**before,key:compiled}
        bootstrap=False
        if form_changes and after is None:
            import form_layout_properties

            bootstrap=any(
                form_layout_properties.has_explicit_native(before[bindings[name]])
                or form_layout_properties.explicit_properties(target[name])
                or (form_conditional_appearance.projection_needed(original[name],target[name])
                    and form_conditional_appearance.prepare_layout_change(
                        name,before[bindings[name]],original[name],target[name]) is not None)
                for name in form_changes)
        if definition in changed:
            a=ET.fromstring(original[definition])[0];b=ET.fromstring(target[definition])[0]
            edits=partial_compilation.inline_changes(a,b)
            import characteristic_type_fill_export
            from owner_declaration_export import needs_whole_owner
            from legacy_exchange_plan_export import legacy_header
            import owner_type_links
            import xml_metadata_references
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
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if after is None:
            try:
                after=overlay(request,platform,oid,{oid:saved},before,original,target,bindings,options,changed,executable,supplied,work)
            except ibcmd_backend.CompilationRejected as error:
                import form_conditional_appearance
                from legacy_form_visual_export import project

                keys={bindings[name] for name in form_changes}
                rule_rejected=form_conditional_appearance.is_cf_overlay_rejection(error)
                if ('overlay_failed' not in error.codes
                        or not any(key in str(error) and (project(before[key]) is not None
                            or rule_rejected and form_conditional_appearance.has_verified_rules(before[key])) for key in keys)):
                    raise
                if form_files:raise
                if partial_baseline.scan(directory)!=snapshot:
                    raise ValueError('Addressed target files changed during compilation')
                import object_lifecycle

                return object_lifecycle.prepare(request,fetcher=fetcher)
        if form_files:
            import native_form_reader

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
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        overrides={key:after[key] for key in before if donor is None or key==oid or key in selected}
        rendered=object_xml_changes.owned_files(object_xml_changes.export(executable,platform,supplied,oid,work/'after',overrides=overrides,**render_options),oid)
        for name in optional:
            if name in target:rendered.setdefault(name,b'')
        differences=sorted(name for name in rendered.keys()|target.keys() if not matches_addressed_export(
            name,target.get(name),rendered.get(name),record,after[oid],platform,changed=name in changed))
        if differences:
            # The stock processor overlay can retain a previous tabular FillValue.
            processor_declaration = kind == 'DataProcessor' and differences == [definition] and definition in changed
            if not form_files and (processor_declaration or all(name in changed and options.get(name)=='--form-xml' for name in differences)):
                if partial_baseline.scan(directory)!=snapshot:
                    raise ValueError('Addressed target files changed during compilation')
                import object_lifecycle

                return object_lifecycle.prepare(request,fetcher=fetcher)
            raise ValueError('Addressed compiler reverse export differs from whole target files: '+', '.join(differences))
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed target files changed during compilation')
    if donor is not None:
        if partial_compilation.stamp(donor)!=donor_stamp:raise ValueError('form_cf changed during addressed compilation')
        target={name:raw for name,raw in target.items() if name not in omitted}
    entry=compiled_content(oid,saved,before,after,collections,platform=platform)
    if form_files:
        import native_configuration_reader

        if before[oid]!=after[oid]:raise ValueError('Addressed form files changed the owner body')
        version_code=native_configuration_reader.configuration_version(
            native.Parser(root_body.decode('utf-8-sig')).documents(),root_id,platform)
        result=finalize(request,{oid:entry},{oid:saved},after,original,target,review,packed_bodies=packed)
        return dict(result,version_code=version_code,version_code_resolved=True)
    return finalize(request,{oid:entry},{oid:saved},after,original,target,review)


def prepare_adopted_resource(request,oid,saved,before,packed,submitted,snapshot,codec):
    """Compile one retained resource using its pinned extension context."""
    import addressed_extension_resources as scoped_resources
    import extension_image
    import extension_preparation
    import extension_properties
    import extension_property_states
    import extension_resource_relations
    import native_configuration_reader
    import object_resources
    import opaque_templates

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
                                                         files,extension_preparation.extension_files(working),result,platform)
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
        packet=finalize(request,{oid:entry},objects if relations else {oid:saved},after,original,target,review,
                        packed_bodies=packed if after[oid]==before[oid] else None)
        version=native_configuration_reader.configuration_version(root_documents,root,platform)
        return dict(packet,version_code=version,version_code_resolved=True)


def verify_template_style_context(path, original, target, files, documents, root, platform, descriptions):
    """Do not resolve a new style name as a platform constant in an open scope."""
    import native_configuration_reader
    import xml_metadata_references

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
    import module_commit

    layout,module,oid=(route[key] for key in ('path','module','owner_id'))
    _,references=partial_form_files.layout_dependencies(original[layout],target[layout])
    if any(references):return None
    work=work/'addressed-form';work.mkdir()
    base=work/'base.cf'
    cf_records.write_fragment(base,fragment_records({oid:saved},before))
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


def matches_addressed_export(path,target,rendered,record,body,platform,*,changed):
    equal=xml_compare.file_equal(path,target,rendered)
    if (record['kind']=='CalculationRegister' and path==record['path'] and target is not None
            and rendered is not None and (changed or not equal)):
        return calculation_register_search.matches_export(path,target,rendered,body,platform,record['id'],record['name'])
    return equal


def compiled_content(oid,saved,before,after,collections,*,features=None,relations=None,platform=None):
    """Bind verified compiler bytes to protocol metadata, without packaging."""
    touched={key for key in before if before[key]!=after[key]}
    body=after[oid];updates={key:after[key] for key in touched-{oid}}
    content=native_content.compiled_stream_updates(copy.deepcopy(saved),saved,body,oid,updates,
        packed_versions=repository_metadata.revision(saved[0])=='6',platform=platform)
    if features is not None:content.docs[0][13]=[native.atom(len(features))]+[native.atom(value) for value in features]
    if relations is not None:content.docs[0][14]=relations
    content.docs[0][12]=[native.atom(len(collections))]+[
        [native.atom(group['class_id']),native.atom(len(group['ids']))]+[native.atom(key) for key in group['ids']] for group in collections]
    return content


def addressed_child_group_proof(metadata,body):
    """Derive complete collection order from the body of an addressed record."""
    groups=metadata_context.child_groups(metadata)
    cls=native.val(metadata[2])
    kind=metadata_identifiers.class_labels().get(cls)
    if kind is None:
        if groups:raise ValueError('Unknown addressed child collection owner')
        return {}
    kind=native_streams.family(kind)
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    native_groups=native_object_reader.stored_collections(documents,kind,groups)
    if not groups and not any(native_groups.values()):return {}
    return dict(metadata_kind=kind,**metadata_context.child_group_proof(metadata,native_groups,addressed=True))


def finalize(request,contents,objects,after,original,target,review,*,context=None,packed_bodies=None):
    """One final graph and packet for proven existing-object contents."""
    platform=request['platform'];supplied=request['sources'];changed=sorted(contents)
    if not changed:raise ValueError('Cannot finalize an empty addressed packet')
    descriptors=dict(request.get('_source_descriptors',{}))
    descriptors[request['object_id']]=dict(descriptors.get(request['object_id'],{}),**supplied['description'])
    sources=[];verification=[];externals=[]
    for oid in changed:
        entry=contents[oid];m=objects[oid][0];descriptor=descriptors.get(oid,{})
        if [native.val(value) for value in entry.docs[0][3:5]]!=[native.val(value) for value in m[3:5]]:
            raise ValueError('Addressed overlay changed repository ownership')
        original_version=packets.descriptor_version(m,7,descriptor.get('original'))
        source_local=packets.descriptor_version(m,8,descriptor.get('local'))
        source_desc=packets.description(m,original_version,source_local)
        source_desc.update(version=int(native.val(m[5])),own_version=int(native.val(m[6])),deleted=False);sources.append(source_desc)
        local=packets.content_version(entry.body);packets.commit_metadata(entry.docs[0],original_version,local)
        header=entry.docs[0]
        verification.append(dict(entry.verification(),
            class_id=native.val(header[2]),parent_id=native.val(header[3]),owner_id=native.val(header[4]),
            metadata_name=native.val(header[9]),position=int(native.val(header[10])),
            features=[native.val(value) for value in header[13][1:]],relations=native.metadata_relations(header[14]),
            **addressed_child_group_proof(header,entry.body)))
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
    # Compilation can read the entire snapshot. Existing-content operations
    # have no structural context rows to add to the wire request.
    selected={oid:objects[oid] for oid in changed}
    updated={oid:contents[oid].docs for oid in changed}
    descriptions,requested=packets.project_request(updated,changed)
    version_code='';version_resolved=False
    if context is not None:
        import native_configuration_reader
        root_body=after.get(context.root,context.image[context.root])
        version_code=native_configuration_reader.configuration_version(native.Parser(root_body.decode('utf-8-sig')).documents(),context.root,platform)
        version_resolved=True
    packed_bodies=packed_bodies or {}
    records=(contents[oid].packet_record(packed_body=packed_bodies.get(oid)) for oid in changed)
    fields,_=packets.preparation_payload(configuration_commit.final_graph(selected,updated,changed,set()),records,request.get('packet_output'))
    fields.update(repository_metadata.source_revision_fields(objects[oid][0] for oid in changed))
    return dict(has_changes=True,review=review,source_files=original,target_files=target,source_descriptions=sources,
        **fields,descriptions=descriptions,requested=requested,changed_ids=changed,new_ids=[],removed_ids=[],
        verification=verification,externals=externals,
        version_code=version_code,version_code_resolved=version_resolved,repository=supplied['repository'],platform=platform,repository_version=supplied['repository_version'])


def finalize_bound(request,context,bound):
    if not bound.contents:
        return dict(has_changes=False,source_files=bound.source_files,target_files=bound.target_files,review=bound.review)
    return finalize(request,bound.contents,context.objects,bound.after,bound.source_files,bound.target_files,bound.review,context=context)


def bind_module_paths(context, paths, platform, *, require_selected=True):
    """Prove each module's ownership through the pinned native registrations."""
    import module_commit
    import native_commands
    import native_object_profiles
    import native_owner_paths
    import object_resources
    from object_lifecycle import native_root_feature

    requested = {path: native_streams.module_source_path(path) for path in paths}
    declarations = {declaration for declaration, _, _ in requested.values()}
    owners = object_resources.declaration_owners(context,declarations)
    if require_selected and context.oid not in owners.values():
        raise ValueError('Module path does not match the selected managed form or standalone module owner')
    if owners.keys()!=declarations:
        raise ValueError('Unknown module owner path: '+min(declarations-owners.keys()))
    chains = [native_owner_paths.owner_chain(context.data, oid) for oid in owners.values() if oid!=context.root]
    context.load_bodies({context.root, *(oid for chain in chains for oid, _, _ in chain)})
    proven = {path: (oid, kind) for oid, kind, _, path in native_owner_paths.declarations(
        context.data, lambda oid: (None, context.image[oid]), platform, chains, declarations, label='Module')}
    if 'Configuration.xml' in declarations:
        proven['Configuration.xml'] = context.root, 'Configuration'
    if {path: oid for path, (oid, _) in proven.items()} != owners:
        raise ValueError('Module paths differ from native ownership')
    for oid in owners.values():
        compiled_metadata.verify_update_owner(context.frames[oid], oid, context.objects, context.root,
            platform, context.image.get)
    root_feature = native_root_feature(context) if context.root in owners.values() else None
    bindings = {}
    command_streams = {}
    for path, (declaration, relative, command) in requested.items():
        oid, kind = proven[declaration]
        embedded = relative == native_streams.FORM_MODULE_SUFFIX.lstrip('/')
        if embedded:
            if kind not in ('Form', 'CommonForm'):
                raise ValueError('Module path does not match a managed form: '+path)
            (key,) = (oid+suffix for suffix, route in native_streams.routes(kind).items() if route['codec']=='ManagedForm')
        elif command is not None:
            if oid not in command_streams:
                layout = native_object_profiles.layout(kind, platform)
                body = native.Parser(context.image[oid].decode('utf-8-sig')).documents()[0]
                command_streams[oid] = native_commands.named_module_streams(body, layout, context.objects[oid][0])
            key = command_streams[oid].get(command)
            if key is None:
                raise ValueError('Unknown native inline command: '+path)
        else:
            identity = root_feature if oid==context.root else oid
            key = identity + module_commit.route(kind, relative)['suffix']
        if key not in context.rows[oid]['externals'] and (embedded or key in context.owners):
            raise ValueError('The selected module slot cannot be bound to this owner: '+path)
        bindings[path] = (oid, key, embedded)
    if len({key for _,key,_ in bindings.values()})!=len(bindings):
        raise ValueError('Multiple files identify the same native module stream')
    return bindings


def bind_module_removals(context, bindings, paths, removals):
    if conflict := paths & removals.keys():
        raise ValueError('Module removal has a competing BSL file: '+min(conflict))
    result = {}
    for path, version in sorted(removals.items()):
        oid, key, embedded = bindings[path]
        if embedded:
            raise ValueError('Embedded form module shares its layout stream: '+path)
        current=context.rows[oid]['externals'].get(key)
        if not repository_metadata.matches_cached_version(current,version):
            raise ValueError('Module stream version changed since removal was requested: '+path)
        result[key] = dict(owner_id=oid, path=path, version=current)
    return result


def describe_module_removal(key, proof, raw):
    from module_commit import source_text

    note = f'Delete {proof["path"]} ({key}, {proof["version"]})\n'
    try:
        return source_text(raw).encode('utf-8'), note
    except ValueError:
        return None, note+'Native module SHA-256: '+repository_cache.digest(raw)+'\n'


def prepare_module_group(request, context, directory, snapshot, paths, work, removals):
    """Prepare whole BSL edits and explicit standalone stream removals."""
    import module_commit
    import native_form_reader

    bindings = bind_module_paths(context, paths | removals.keys(), request['platform'])
    removed_streams = bind_module_removals(context, bindings, paths, removals)
    before = context.read({key for _, key, _ in bindings.values() if key in context.owners})
    embedded_only = all(embedded for _, _, embedded in bindings.values())
    originals, targets, changed, diffs = {}, {}, [], []
    for path in sorted(paths):
        _, key, embedded = bindings[path]
        if embedded:
            original = native.val(native_form_reader.bundle(before[key])[2])
        else:
            original = module_commit.source_text(before[key]) if key in before else ''
        originals[path] = original.encode('utf-8')
        if snapshot[path]['bytes']>limits.get('module_bytes'):
            raise ValueError('Addressed BSL exceeds module_bytes')
        target = (directory/path).read_bytes()
        if repository_cache.digest(target)!=snapshot[path]['sha256']:
            raise ValueError('Addressed module inputs changed')
        replacement = module_commit.addressed_text(target)
        targets[path] = target
        if not xml_compare.file_equal(path, originals[path], target):
            changed.append(path)
            diffs.append(object_changes.text_diff(original, replacement, path))
    for key, proof in removed_streams.items():
        path = proof['path']
        original, note = describe_module_removal(key, proof, before[key])
        diffs.append(note)
        if original is not None:
            originals[path] = original
            diffs.append(object_changes.text_diff(original.decode('utf-8'), '', path))
    source_files = {path: raw for path, raw in originals.items()
                    if raw or (bindings[path][1] in before and not bindings[path][2])}
    compiler_name = 'ibcmd-load-addressed-form-module' if embedded_only else 'ibcmd-load-addressed-modules'
    review=dict(addressed=True,has_changes=bool(changed or removals),
        complete_cf_required=False,captured=False,committed=False,changed_files=changed,deleted_files=sorted(removals),
        diff=''.join(diffs),compilation_context=dict(object_ids=[],body_ids=sorted(context.frames),stream_names=sorted(before)))
    if changed or not removals:review['compiler']=compiler_name
    if removals:review['module_removals']=removals
    if not review['has_changes']:
        if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed module inputs changed')
        return dict(has_changes=False,review=review,source_files=source_files,target_files=targets)

    selected_ids = {bindings[path][0] for path in set(changed)|removals.keys()}
    selected = {oid: context.objects[oid] for oid in selected_ids}
    changed_streams = {bindings[path][1] for path in changed}
    records = {**{oid: context.image[oid] for oid in selected},
               **{key: before[key] for key in changed_streams & before.keys()}}
    descriptors = {oid: context.snapshot_descriptors[oid] for oid in selected if oid in context.snapshot_descriptors}
    if selected.keys() - (descriptors.keys() | {context.oid}):
        raise ValueError('Missing source descriptor for another module owner')
    after = compile_module_edits(request, selected, records, bindings, originals, targets, changed, work) if changed else records
    updates = defaultdict(dict)
    for path in removals:
        oid, key, _ = bindings[path]
        updates[oid][key] = None
    for path in changed:
        oid, key, embedded = bindings[path]
        if embedded:
            partial_form_files.verify_module_only(records[key], after[key], path, targets[path])
        elif not xml_compare.file_equal(path, module_commit.source_text(after[key]).encode('utf-8'), targets[path]):
            raise ValueError('Compiled standalone module differs from whole target file: '+path)
        updates[oid][key] = after[key]
    contents = {oid: native_content.compiled_stream_updates(copy.deepcopy(saved), saved, records[oid], oid, updates[oid],
                    packed_versions=repository_metadata.revision(saved[0])=='6',platform=request['platform'])
                for oid, saved in selected.items()}
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed module inputs changed')
    return finalize(dict(request,_source_descriptors=descriptors),contents,context.objects,after,
        source_files,targets,review,context=context)


def compile_module_edits(request, selected, records, bindings, originals, targets, changed, work):
    from module_commit import pack_default_module, recover_modules

    platform = request['platform']
    fragment=fragment_records(selected,records)
    base,output,indexed=work/'form-source.cf',work/'form-target.cf',work/'form-module'
    cf_records.write_fragment(base,fragment)
    packed_paths = {}
    for path in changed:
        _, key, embedded = bindings[path]
        if not embedded and (key not in records or records[key].startswith(b'\xef\xbb\xbf')):
            packed_paths[path] = key
    indexed_paths = [path for path in changed if path not in packed_paths]
    if indexed_paths:
        partial_form_files.module_index(indexed,base,{path:originals[path] for path in indexed_paths},
            {path:bindings[path][1] for path in indexed_paths},platform)
        for path in indexed_paths:
            (indexed/path).write_bytes(targets[path])
    config=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(base)),
                compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(config) as compiler:
        after = dict(fragment)
        if indexed_paths:
            compiler.execute('cf','load',indexed,output,'--base',base,'--platform',platform)
            after=cf_records.read_fragment(output)
        untouched = records.keys() - {bindings[path][1] for path in indexed_paths}
        if set(after)!=set(fragment) or any(after[key]!=records[key] for key in untouched):
            raise ValueError('Module compiler changed native fragment content')
        ordinary_paths = {bindings[path][1]: (path, path) for path in indexed_paths if not bindings[path][2]}
        recovered = recover_modules(compiler, compiler.work, records, after.get,
            ordinary_paths, originals, targets)
        after.update((key, native.inflate(blob.read_bytes())) for key, blob in recovered.items())
        for path, key in packed_paths.items():
            blob = pack_default_module(compiler, compiler.work/key, targets[path].decode('utf-8-sig'))
            after[key] = native.inflate(blob.read_bytes())
    return after


def fragment_records(source_objects,before):
    members=dict(before);stamps={'':str(uuid.uuid4()),'versions':str(uuid.uuid4())}
    for key,docs in source_objects.items():
        versions=object_xml_changes.compiler_record_versions(docs[0])
        for name,value in {key:versions['local'],**versions['externals']}.items():
            if name in stamps and stamps[name]!=value:raise ValueError('Conflicting addressed source version stamp')
            stamps[name]=value
    members['versions']=native.text_bytes([[native.atom(1),native.atom(len(stamps))]+[
        atom for key,value in sorted(stamps.items()) for atom in (native.atom(key,True),native.atom(value))]])
    return members


def overlay(request,platform,oid,source_objects,before,original,target,bindings,options,changed,executable,supplied,work):
    """Existing-record route shared by ordinary addressed whole-file edits."""
    from form_standard_pictures import compiler_source

    members=fragment_records(source_objects,before)
    base=work/'fragment.cf';cf_records.write_fragment(base,members);current=base;args=[];modules=[]
    for i,name in enumerate(changed):
        if options[name]=='form-module':modules.append(name);continue
        key=bindings[name];raw=target[name]
        if options[name]=='--form-xml':
            raw=compiler_source(raw)
        if options[name]=='--metadata-xml' and key in source_objects:
            metadata=source_objects[key][0];class_id=native.val(metadata[2])
            if class_id==metadata_identifiers.class_id('CalculationRegister'):
                raw=calculation_register_search.compiler_xml(raw,key,native.val(metadata[9]))
            elif class_id==metadata_identifiers.class_id('WebService'):
                text=raw.decode('utf-8-sig')
                compiler_xml=xml_qnames.webservice_source(text)
                if compiler_xml!=text:raw=compiler_xml.encode('utf-8')
        path=work/(str(i)+Path(name).suffix);path.write_bytes(raw);args.extend([options[name],key+'='+str(path)])
    with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=str(executable),base_cf=str(base)),compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
        if args:
            current=work/'overlay.cf';compiler.execute('cf','overlay',base,current,'--platform',platform,*args)
        if modules:
            image=cf_records.read_fragment(current)
            files={}
            owners={bindings[name].partition('.')[0] for name in modules}
            if not owners<=source_objects.keys():raise ValueError('Form module overlay owner is absent from selected sources')
            for owner in sorted(owners):
                keys={bindings[name] for name in modules if bindings[name].partition('.')[0]==owner}
                exported=object_xml_changes.export(executable,platform,supplied,owner,work/('intermediate-'+owner),
                    overrides={key:image[key] for key in before if '.' not in key or key in keys},
                    selected_assets=keys,verify_form_owner=True)
                if any(name in files and files[name]!=raw for name,raw in exported.items()):raise ValueError('Conflicting intermediate form export path')
                files.update(exported)
            indexed=work/'module-source';indexed.mkdir();partial_form_files.module_index(indexed,current,files,bindings,platform)
            for name in modules:
                path=indexed/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(target[name])
            output=work/'modules.cf';compiler.execute('cf','load',indexed,output,'--base',current,'--platform',platform);current=output
        after=cf_records.read_fragment(current)
        if after.keys()!=members.keys():raise ValueError('Addressed compiler changed record inventory')
        for name in modules:
            key=bindings[name]
            try:partial_form_files.verify_module_only(image[key],after[key],name,target[name])
            except ValueError as error:raise ibcmd_backend.ExportMismatch(str(error)) from error
        if 'Configuration.xml' in changed:
            import root_prefix_projection

            root=bindings['Configuration.xml']
            try:
                after[root]=root_prefix_projection.restore_xml_body(
                    before[root],after[root],root,platform,target['Configuration.xml'])
            except ValueError as error:
                raise ibcmd_backend.ExportMismatch(str(error)) from error
        touched={key for key in before if before[key]!=after[key]}
        if touched-set(bindings[name] for name in changed):raise ValueError('Addressed compiler changed an unselected record')
        import module_commit
        paths={bindings[name]:(name,name) for name in changed if options[name]=='--module'}
        packed=module_commit.recover_modules(compiler,compiler.work,before,after.get,paths,original,target)
        after.update((key,native.inflate(blob.read_bytes())) for key,blob in packed.items())
    return {name:after[name] for name in before}


def description_version(metadata):return int(native.val(metadata[5]))
