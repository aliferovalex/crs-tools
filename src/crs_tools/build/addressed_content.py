"""Validate addressed snapshots, compile selected records and finalize their packet."""

from pathlib import Path
import base64
import copy
import uuid

from crs_tools.build import ibcmd_backend
from crs_tools.cache import repository_cache
from crs_tools.changes import (
    calculation_register_search,
    native_content,
    packet_builder as packets,
    partial_form_files,
    xml_compare,
)
from crs_tools.exports import object_xml_changes
from crs_tools.formats import cf_records, native_metadata as native, xml_qnames
from crs_tools.metadata import metadata_identifiers, native_object_reader, native_streams
from crs_tools.repository import external_data, metadata_context, repository_metadata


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
    supplied=request['sources']
    descriptors=dict(request.get('_source_descriptors',{}))
    descriptors[request['object_id']]=dict(descriptors.get(request['object_id'],{}),**supplied['description'])
    root = None if context is None else (context.root, after.get(context.root,context.image[context.root]))
    packet = assemble_verified(request, contents, objects, root, descriptors, packed_bodies)
    return dict(packet,review=review,source_files=original,target_files=target)


def assemble_verified(request, contents, objects, root, descriptors, packed_bodies=None):
    """Keep compilation dependencies out of an existing-content request."""
    supplied = request.get('sources', request)
    platform=request['platform'];changed=sorted(contents)
    if not changed:raise ValueError('Cannot finalize an empty addressed packet')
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
    if root is not None:
        from crs_tools.metadata import native_configuration_reader
        root_id,root_body=root
        version_code=native_configuration_reader.configuration_version(native.Parser(root_body.decode('utf-8-sig')).documents(),root_id,platform)
        version_resolved=True
    packed_bodies=packed_bodies or {}
    records=(contents[oid].packet_record(packed_body=packed_bodies.get(oid)) for oid in changed)
    fields,_=packets.preparation_payload(packets.final_graph(selected,updated,changed,set()),records,request.get('packet_output'))
    fields.update(repository_metadata.source_revision_fields(objects[oid][0] for oid in changed))
    return dict(has_changes=True,source_descriptions=sources,
        **fields,descriptions=descriptions,requested=requested,changed_ids=changed,new_ids=[],removed_ids=[],
        verification=verification,externals=externals,
        version_code=version_code,version_code_resolved=version_resolved,repository=supplied['repository'],platform=platform,repository_version=supplied['repository_version'])


def finalize_bound(request,context,bound):
    if not bound.contents:
        return dict(has_changes=False,source_files=bound.source_files,target_files=bound.target_files,review=bound.review)
    return finalize(request,bound.contents,context.objects,bound.after,bound.source_files,bound.target_files,bound.review,context=context)


def fragment_records(source_objects,before):
    members=dict(before);stamps={'':str(uuid.uuid4()),'versions':str(uuid.uuid4())}
    for key,docs in source_objects.items():
        versions=object_xml_changes.compiler_record_versions(docs[0])
        for name,value in {key:versions['local'],**versions['externals']}.items():
            if name in stamps and stamps[name]!=value:raise ValueError('Conflicting addressed source version stamp')
            stamps[name]=value
    members['versions'] = repository_cache.version_bytes(stamps)
    return members


def overlay(request,platform,oid,source_objects,before,original,target,bindings,options,changed,executable,supplied,work):
    """Existing-record route shared by ordinary addressed whole-file edits."""
    from crs_tools.compiler.form_standard_pictures import compiler_source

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
            from crs_tools.exports import root_prefix_projection

            root=bindings['Configuration.xml']
            try:
                after[root]=root_prefix_projection.restore_xml_body(
                    before[root],after[root],root,platform,target['Configuration.xml'])
            except ValueError as error:
                raise ibcmd_backend.ExportMismatch(str(error)) from error
        touched={key for key in before if before[key]!=after[key]}
        if touched-set(bindings[name] for name in changed):raise ValueError('Addressed compiler changed an unselected record')
        from crs_tools.changes import module_commit
        paths={bindings[name]:(name,name) for name in changed if options[name]=='--module'}
        packed=module_commit.recover_modules(compiler,compiler.work,before,after.get,paths,original,target)
        after.update((key,native.inflate(blob.read_bytes())) for key,blob in packed.items())
    return {name:after[name] for name in before}


def description_version(metadata):return int(native.val(metadata[5]))
