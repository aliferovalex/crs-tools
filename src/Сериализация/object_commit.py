"""Addressed whole-file preparation; the native snapshot is the local basis.

Ordinary edits use a selected CF fragment. Inline structure/reference edits use
an addressed declaration closure and stock base-free bootstrap. ibcmd owns every
application conversion; selected export validates whole files. No complete
configuration CF, cache, capture or transport is used here.
"""
import base64,copy,hashlib,re,tempfile,uuid
from pathlib import Path,PurePosixPath
from xml.etree import ElementTree as ET

import compiled_graph,compiled_metadata,configuration_commit,configuration_export as export
import external_data,external_dependencies,ibcmd_backend,metadata_identifiers
import native_content,native_metadata as native,native_streams
import object_changes,object_xml_changes,packet_builder as packets,partial_baseline
import object_view_context
import partial_compilation,platform_profiles,repository_cache,resource_limits as limits
import serialization_context as contexts,xml_compare


def source(request,*,complete=True):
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
            saved=docs;images[oid]=native.inflate(base64.b64decode(row['data'],validate=True))
            for stream in row['externals']:images[stream['name']]=native.inflate(base64.b64decode(stream['data'],validate=True))
    if saved is None:raise ValueError('Selected source snapshot is absent')
    m=saved[0];description=supplied['description']
    if (description['id'],description['class_id'],description['parent_id'],description['name'],description['version'])!=(oid,native.val(m[2]),native.val(m[3]),native.val(m[9]),int(native.val(m[5]))):
        raise ValueError('Addressed source descriptor differs from snapshot')
    if description.get('owner_id',native.val(m[4]))!=native.val(m[4]):
        raise ValueError('Addressed source owner differs from snapshot')
    if description['deleted'] or description['version']!=request['expected_version']:raise ValueError('Addressed source version changed')
    for field,slot in (('original',7),('local',8)):
        value=description.get(field,uuid.UUID(native.val(m[slot])).bytes_le.hex()+'00000000')
        if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{40}',value) or value[:32]!=uuid.UUID(native.val(m[slot])).bytes_le.hex():
            raise ValueError('Addressed source '+field+' version differs from snapshot')
    uuid.UUID(supplied['repository_version']);uuid.UUID(supplied['repository_id'])
    return oid,saved,images,metadata


def module_index(directory,base,files,bindings,platform):
    """An ibcmd tree index over verified selected exports, not native data.

    cf load can replace embedded BSL on a fragment when the exact file/key
    map is supplied. Its index avoids an attempted full-configuration export.
    Hash stamps are deliberately absent so every source is hashed by ibcmd.
    """
    dialect='2.21' if tuple(map(int,platform.split('.')[:2]))>=(8,5) else '2.20'
    lines=['# ibcmd-rs tree index 2','base\t'+limits.file_digest(base),'dialect\t'+dialect,'written\t0']
    for name,raw in sorted(files.items()):
        partial_baseline.relative(name)
        if '\t' in name or '\n' in name or '\r' in name:raise ValueError('Invalid compiler index path')
        path=directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        lines.append(hashlib.sha256(raw).hexdigest()+'\t'+bindings.get(name,'-')+'\t0.0\t'+name)
    (directory/'.ibcmd').mkdir();(directory/'.ibcmd/index.tsv').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def prepare(request,*,fetcher=None):
    platform=request['platform']
    if not platform_profiles.legacy(platform):raise ValueError('Addressed preparation requires legacy profile')
    if not request['sources']['snapshots'] and request['sources'].get('context'):
        import object_lifecycle
        return object_lifecycle.prepare(request,fetcher=fetcher)
    oid,saved,before,metadata=source(request,complete=False);m=saved[0];kind=metadata_identifiers.class_labels().get(native.val(m[2]))
    if kind is None:raise ValueError('Unsupported addressed object class')
    executable=Path(request['executable']);supplied=request['sources'];directory=Path(request['directory'])
    snapshot=partial_baseline.scan(directory)
    target={name:(directory/name).read_bytes() for name in snapshot}
    if any(repository_cache.digest(raw)!=snapshot[name]['sha256'] for name,raw in target.items()):raise ValueError('Addressed input changed while reading')
    for name,raw in target.items():
        if name.endswith('.xml'):xml_compare.document(raw.decode('utf-8-sig'))
    definitions=[];definition_paths={}
    for name,raw in target.items():
        if name.endswith('.xml'):
            root=ET.fromstring(raw)
            if root.tag==export.Q+'MetaDataObject':
                definitions.extend(root)
                for node in root:definition_paths[node.get('uuid')]=name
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
    if kind=='Configuration' or common_attribute or len(definitions)>1 or stored_change or resource_change:
        import object_lifecycle
        return object_lifecycle.prepare(request,fetcher=fetcher)
    if set(before)!={oid,*contexts.external_versions(m[11])}:raise ValueError('Addressed source streams are incomplete')
    with tempfile.TemporaryDirectory(prefix='crs-object-commit-') as temporary:
        work=Path(temporary)
        original=object_xml_changes.owned_files(object_xml_changes.export(executable,platform,supplied,oid,work/'before',verify_form_owner=True),oid)
        definitions=[name for name,raw in original.items() if name.endswith('.xml') and ET.fromstring(raw).tag==export.Q+'MetaDataObject'
                     and any(node.get('uuid')==oid for node in ET.fromstring(raw))]
        if len(definitions)!=1:raise ValueError('Selected metadata definition is ambiguous')
        definition=definitions[0];node=partial_baseline.metadata(work/'before/xml'/definition,oid)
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
        if (set(target)^set(original))-optional:
            recognized={name for name in set(target)|set(original) for row in (routes.values() if owner_node is not None else ())
                if object_resources.matches(row,name)}
            if owner_node is None or ((set(target)^set(original))-optional)-recognized:
                raise ValueError('Addressed target must contain the whole selected object export')
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        for name in optional & (original.keys()|target.keys()):
            original.setdefault(name,b'');target.setdefault(name,b'')
        changed=[name for name in sorted(target) if not xml_compare.file_equal(name,original.get(name),target[name])]
        review=dict(schema=1,object_id=oid,kind=kind,repository_version=supplied['repository_version'],source_version=description_version(m),
                    has_changes=bool(changed),captured=False,committed=False,complete_cf_required=False,
                    changed_files=changed,diff=''.join(object_changes.text_diff(original[name].decode('utf-8-sig'),target[name].decode('utf-8-sig'),name) for name in changed))
        if not changed:return dict(has_changes=False,review=review,source_files=original,target_files=target)
        import xml_metadata_references
        if any(name!=definition and name.endswith('.xml') and
                xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(target[name].decode('utf-8-sig'))
                for name in changed):
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if set(changed)-options.keys():
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        if any(len(target[name])>limits.get('module_bytes') for name in changed if options[name] in ('--module','form-module')):
            raise ValueError('Addressed BSL exceeds module_bytes')
        bootstrap=False
        if definition in changed:
            a=ET.fromstring(original[definition])[0];b=ET.fromstring(target[definition])[0]
            edits=partial_compilation.inline_changes(a,b)
            import xml_metadata_references
            bootstrap=(any(edits.values()) or xml_metadata_references.read(original[definition].decode('utf-8-sig'))
                       !=xml_metadata_references.read(target[definition].decode('utf-8-sig')))
        if bootstrap:
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        after=overlay(request,platform,oid,{oid:saved},before,original,target,bindings,options,changed,executable,supplied,work)
        if compiled_metadata.guid_counts(native.Parser(before[oid].decode('utf-8-sig')).documents())!=compiled_metadata.guid_counts(native.Parser(after[oid].decode('utf-8-sig')).documents()):
            raise ValueError('Addressed native reference changes require dependency reconciliation')
        old_refs=external_dependencies.stream_references(kind,oid,before[oid],{key:before[key] for key in roles},assets)
        new_refs=external_dependencies.stream_references(kind,oid,after[oid],{key:after[key] for key in roles},assets)
        if old_refs!=new_refs:
            import object_lifecycle
            return object_lifecycle.prepare(request,fetcher=fetcher)
        rendered=object_xml_changes.owned_files(object_xml_changes.export(executable,platform,supplied,oid,work/'after',overrides={key:after[key] for key in before},verify_form_owner=True),oid)
        for name in optional:
            if name in target:rendered.setdefault(name,b'')
        differences=sorted(name for name in rendered.keys()|target.keys() if not xml_compare.file_equal(name,target.get(name),rendered.get(name)))
        if differences:
            raise ValueError('Addressed compiler reverse export differs from whole target files: '+', '.join(differences))
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed target files changed during compilation')
    entry=compiled_content(oid,saved,before,after,collections)
    return finalize(request,{oid:entry},{oid:saved},after,original,target,review)


def compiled_content(oid,saved,before,after,collections,*,features=None,relations=None):
    """Bind verified compiler bytes to protocol metadata, without packaging."""
    touched={key for key in before if before[key]!=after[key]}
    body=after[oid];updates={key:after[key] for key in touched-{oid}}
    content=native_content.compiled_stream_updates(copy.deepcopy(saved),saved,body,oid,updates)
    if features is not None:content.docs[0][13]=[native.atom(len(features))]+[native.atom(value) for value in features]
    if relations is not None:content.docs[0][14]=relations
    content.docs[0][12]=[native.atom(len(collections))]+[
        [native.atom(group['class_id']),native.atom(len(group['ids']))]+[native.atom(key) for key in group['ids']] for group in collections]
    return content


def finalize(request,contents,objects,after,original,target,review,*,context=None):
    """One final graph and packet for proven existing-object contents."""
    platform=request['platform'];supplied=request['sources'];changed=sorted(contents)
    if not changed:raise ValueError('Cannot finalize an empty addressed packet')
    descriptors=dict(request.get('_source_descriptors',{}))
    descriptors[request['object_id']]=dict(descriptors.get(request['object_id'],{}),**supplied['description'])
    sources=[];descriptions=[];verification=[];externals=[]
    for oid in changed:
        entry=contents[oid];m=objects[oid][0];descriptor=descriptors.get(oid,{})
        if [native.val(value) for value in entry.docs[0][3:5]]!=[native.val(value) for value in m[3:5]]:
            raise ValueError('Addressed overlay changed repository ownership')
        original_version=packets.descriptor_version(m,7,descriptor.get('original'))
        source_local=packets.descriptor_version(m,8,descriptor.get('local'))
        source_desc=packets.description(m,original_version,source_local)
        source_desc.update(version=int(native.val(m[5])),own_version=int(native.val(m[6])),deleted=False);sources.append(source_desc)
        local=packets.content_version(entry.body);packets.commit_metadata(entry.docs[0],original_version,local)
        descriptions.append(packets.description(entry.docs[0],original_version,local))
        verification.append(dict(id=oid,body_sha256=repository_cache.digest(entry.body),
            class_id=native.val(entry.docs[0][2]),parent_id=native.val(entry.docs[0][3]),owner_id=native.val(entry.docs[0][4]),
            metadata_name=native.val(entry.docs[0][9]),position=int(native.val(entry.docs[0][10])),
            features=[native.val(value) for value in entry.docs[0][13][1:]],relations=native.metadata_relations(entry.docs[0][14]),
            streams=native_content.stream_proof(entry.externals,after)))
        externals.extend(dict(object_id=oid,**row) for row in entry.externals)
    updated=dict(objects,**{oid:entry.docs for oid,entry in contents.items()})
    packet=packets.assemble(configuration_commit.final_graph(objects,updated,changed,set()),[
        packets.ObjectRecord(oid,native.text_bytes(contents[oid].docs),native.compress(contents[oid].body),contents[oid].streams) for oid in changed])
    if len(packet)>limits.get('packet_bytes'):raise ValueError('Addressed packet exceeds packet_bytes')
    version_code='';version_resolved=False
    if context is not None:
        import native_configuration_reader
        root_body=after.get(context.root,context.image[context.root])
        version_code=native_configuration_reader.configuration_version(native.Parser(root_body.decode('utf-8-sig')).documents(),context.root,platform)
        version_resolved=True
    return dict(has_changes=True,review=review,source_files=original,target_files=target,source_descriptions=sources,
        data=base64.b64encode(packet).decode(),descriptions=descriptions,requested=descriptions,changed_ids=changed,new_ids=[],removed_ids=[],
        verification=verification,externals=externals,
        version_code=version_code,version_code_resolved=version_resolved,repository=supplied['repository'],platform=platform,repository_version=supplied['repository_version'])


def finalize_bound(request,context,bound):
    if not bound.contents:
        return dict(has_changes=False,source_files=bound.source_files,target_files=bound.target_files,review=bound.review)
    return finalize(request,bound.contents,context.objects,bound.after,bound.source_files,bound.target_files,bound.review,context=context)


def overlay(request,platform,oid,source_objects,before,original,target,bindings,options,changed,executable,supplied,work):
    """Existing-record route shared by ordinary addressed whole-file edits."""
    members=dict(before);stamps={'':str(uuid.uuid4()),'versions':str(uuid.uuid4())}
    for key,docs in source_objects.items():
        for name,value in {key:native.val(docs[0][8]),**contexts.external_versions(docs[0][11])}.items():
            if name in stamps and stamps[name]!=value:raise ValueError('Conflicting addressed source version stamp')
            stamps[name]=value
    members['versions']=native.text_bytes([[native.atom(1),native.atom(len(stamps))]+[
        atom for key,value in sorted(stamps.items()) for atom in (native.atom(key,True),native.atom(value))]])
    base=work/'fragment.cf';ibcmd_backend.write_fragment(base,members);current=base;args=[];modules=[]
    for i,name in enumerate(changed):
        if options[name]=='form-module':modules.append(name);continue
        path=work/(str(i)+Path(name).suffix);path.write_bytes(target[name]);args.extend([options[name],bindings[name]+'='+str(path)])
    with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=str(executable),base_cf=str(base)),compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
        if args:
            current=work/'overlay.cf';compiler.execute('cf','overlay',base,current,'--platform',platform,*args)
        if modules:
            image=ibcmd_backend.read_fragment(current)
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
            indexed=work/'module-source';indexed.mkdir();module_index(indexed,current,files,bindings,platform)
            for name in modules:
                path=indexed/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(target[name])
            output=work/'modules.cf';compiler.execute('cf','load',indexed,output,'--base',current,'--platform',platform);current=output
    after=ibcmd_backend.read_fragment(current)
    if after.keys()!=members.keys():raise ValueError('Addressed compiler changed record inventory')
    touched={key for key in before if before[key]!=after[key]}
    if touched-set(bindings[name] for name in changed):raise ValueError('Addressed compiler changed an unselected record')
    return {name:after[name] for name in before}


def description_version(metadata):return int(native.val(metadata[5]))
