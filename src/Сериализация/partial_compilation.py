"""Compile materialized whole files over a complete immutable CF.

This local artifact is not a repository packet or a promoted baseline. Sparse
absence never deletes data. ibcmd compiles whole selected files; structural
changes use a verified bootstrap context and preserve unselected packed rows.
"""
from pathlib import Path
import shutil
import uuid

import ibcmd_backend
import configuration_export as export
import native_streams
import partial_vendor_support
import native_metadata as native
import partial_baseline as partial
import repository_baseline as baseline
import repository_cache
import resource_limits as limits
import xml_compare
import object_changes
import partial_form_files
import partial_resource_files
import bootstrap_context
import native_collections
import export_coverage


def stamp(path):
    value=path.stat()
    return value.st_size,value.st_mtime_ns,value.st_ino


def publish(result,output,expected,file_rows,difference,destination,*,attachments=None):
    """Publish a checked CF and exact whole-file inputs as one local artifact."""
    output_stamp=stamp(output);diff_bytes=difference.encode('utf-8')
    result.update(diff_sha256=repository_cache.digest(diff_bytes),compiled_cf_sha256=limits.file_digest(output))
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.parent/('.crs-compile-'+uuid.uuid4().hex);temporary.mkdir()
    try:
        shutil.copyfile(output,temporary/'compiled.cf')
        for name,path in (attachments or {}).items():
            if partial.relative(name)!=name or '/' in name:raise ValueError('Unsafe compilation proof attachment')
            checksum=limits.file_digest(path);shutil.copyfile(path,temporary/name)
            if limits.file_digest(temporary/name)!=checksum:raise ValueError('Compilation proof copy checksum mismatch')
        if limits.file_digest(temporary/'compiled.cf')!=result['compiled_cf_sha256']:raise ValueError('Compiled CF copy checksum mismatch')
        if stamp(output)!=output_stamp:raise ValueError('Compiled CF changed before publication')
        (temporary/'changes.diff').write_bytes(diff_bytes)
        result['submitted_files']={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=file_rows[name]['owner_ids'])
                                   for name,raw in expected.items()}
        from export_snapshot import write_files
        write_files(temporary/'submitted',expected,exclusive=True)
        partial.json_file(temporary/'review.json',result)
        temporary.rename(destination)
    finally:
        if temporary.exists():
            if temporary.is_symlink() or temporary.resolve().parent!=destination.parent:raise ValueError('Unsafe temporary compilation directory')
            shutil.rmtree(temporary)
    return dict(result,compiled_cf=str(destination/'compiled.cf'),review_file=str(destination/'review.json'),
                review_sha256=limits.file_digest(destination/'review.json'),diff_file=str(destination/'changes.diff'))


def frozen_file(base,name,row):
    path=base/partial.relative(name)
    if path.is_symlink() or base.resolve() not in path.resolve().parents or path.stat().st_size!=row['bytes']:
        raise ValueError('Missing, changed or unsafe frozen partial file: '+name)
    if limits.file_digest(path)!=row['sha256']:raise ValueError('Frozen source file was modified: '+name)
    return path


def unchanged_metadata(data,frozen,submitted,selected):
    """Preservation candidates; callers separately check retired native links."""
    result=set()
    for oid in selected:
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is None:continue
        name=definition['path'];row=data['files'].get(name)
        if row is not None and name in submitted and xml_compare.file_equal(name,frozen_file(frozen,name,row).read_bytes(),submitted[name]):
            result.add(oid)
    return result


def topology(node):
    """The local overlay stage preserves identities and structural ownership."""
    identities={};stored={};generated=[];contained=[]
    def visit(element,parent):
        owner=element.get('uuid')
        if owner:
            if owner in identities:raise ValueError('Duplicate partial XML metadata UUID')
            identities[owner]=(element.tag,parent,element.findtext(export.Q+'Properties/'+export.Q+'Name'));parent=owner
        local=element.tag.rsplit('}',1)[-1]
        if local=='ChildObjects':
            for child in element:
                if 'uuid' not in child.attrib:
                    stored.setdefault((parent,child.tag),[]).append(child.text or '')
        if element.tag=='{http://v8.1c.ru/8.3/xcf/readable}GeneratedType':
            generated.append((parent,tuple(sorted(element.attrib.items())),element.findtext('{http://v8.1c.ru/8.3/xcf/readable}TypeId'),element.findtext('{http://v8.1c.ru/8.3/xcf/readable}ValueId')))
        if element.tag=='{http://v8.1c.ru/8.3/xcf/readable}ContainedObject':
            contained.append(tuple((child.tag,child.text or '') for child in element))
        for child in element:visit(child,parent)
    visit(node,None)
    return identities,sorted((parent,tag,tuple(names)) for (parent,tag),names in stored.items()),sorted(generated),sorted(contained)


def inline_changes(source,target,*,allow_stored=False,allow_rename=False):
    """Permit inline edits, preserving stored owners, classes and type roles.

    These declarations are checked again against compiled bytes when binding
    the packet. No application data is written or inferred from sparse files.
    """
    a,b=topology(source),topology(target);oid=source.get('uuid')
    if (not oid or target.get('uuid')!=oid or a[0].get(oid)[:2]!=b[0].get(oid)[:2]
            or (not allow_rename and a[0].get(oid)!=b[0].get(oid))
            or (not allow_stored and a[1]!=b[1]) or a[3]!=b[3]):
        raise ValueError('Partial structural changes to stored owners need identity/graph preparation')
    for key in a[0].keys()&b[0].keys():
        if a[0][key][:2]!=b[0][key][:2]:raise ValueError('Partial inline metadata cannot change class or parent')
    surviving=a[0].keys()&b[0].keys()
    def types(rows):
        result={}
        for owner,attrs,type_id,value_id in rows:
            if owner not in surviving:continue
            attributes=dict(attrs)
            if (allow_rename and a[0][oid][2]!=b[0][oid][2]) or owner!=oid and a[0][owner][2]!=b[0][owner][2]:attributes.pop('name',None)
            result.setdefault(owner,[]).append((tuple(sorted(attributes.items())),type_id,value_id))
        return {key:sorted(values) for key,values in result.items()}
    if types(a[2])!=types(b[2]):raise ValueError('Partial inline changes cannot alter surviving generated identities or roles')
    return dict(added=sorted(b[0].keys()-a[0].keys()),removed=sorted(a[0].keys()-b[0].keys()),
                renamed=sorted(key for key in surviving if a[0][key][2]!=b[0][key][2]))


def opaque_root_option(routes,key,name):
    route=routes.get(key)
    if route is None:return None
    if route['path']==name:return route['option']
    if route['option']=='bootstrap-root-resource':
        import object_resources
        if object_resources.matches(route,name):return route['option']
    return None


def sources(data,frozen,working,wanted,*,snapshot=None):
    """Bind every selected file to the frozen exporter ownership report."""
    if any(not isinstance(oid,str) for oid in wanted):raise ValueError('Select partial object_ids as UUID strings')
    selected=set(wanted)
    if not selected or len(selected)!=len(wanted) or not selected<=data['objects'].keys():
        raise ValueError('Select unique existing partial object_ids')
    if any(data['objects'][oid]['definition'] is None and oid!=data['root_id'] for oid in selected):
        raise ValueError('Partial XML compilation requires a source metadata definition')
    if snapshot is None:snapshot=partial_resource_files.scan_working(data,frozen,working)
    snapshot=partial_vendor_support.editable_snapshot(data,snapshot,working,frozen=frozen)
    resources=partial_resource_files.resolve(data,frozen,snapshot)
    root_routes=partial_resource_files.opaque_root_routes(data)
    files=resources['files']
    records={}
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        path=definition['path']
        node=partial.metadata(frozen_file(frozen,path,data['files'][path]),oid,data['files'][path]['sha256'])
        records[oid]=dict(id=oid,kind=definition['kind'],path=path,node=node)
    owners=native_streams.asset_owners(records)
    file_records={}
    for key,entry in data['entries'].items():
        if entry['owner_id'] in selected:
            for name in entry['outputs']:file_records.setdefault(name,[]).append(key)
    for name,key in resources['bindings'].items():file_records[name]=[key]
    form_modules=partial_form_files.modules(data)
    for name,(_,key) in form_modules.items():
        if name in snapshot and name not in data['files']:file_records[name]=[key]
    changed=[];arguments={};expected={}
    for name,row in files.items():
        # Dump info is a service version map, never submitted application data.
        # A successful baseline promotion leaves working application files alone,
        # so its old dump info may legitimately lag behind the frozen basis.
        if name=='ConfigDumpInfo.xml' or name in data.get('vendor_support',{}) and name not in snapshot:continue
        owned=set(row['owner_ids'])
        if owned & selected:
            if owned-selected or len(owned)!=1:raise ValueError('Selected partial file has shared ownership: '+name)
            if name not in snapshot:
                if name in form_modules:
                    raise ValueError('Materialize the existing form module or create an empty Module.bsl to clear it; sparse absence does not delete: '+name)
                raise ValueError('Materialize every selected owner file before compilation: '+name)
            if name in data['files']:frozen_file(frozen,name,row)
            raw=(working/name).read_bytes()
            if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Partial files changed while staging')
            expected[name]=raw
        if name not in snapshot or snapshot[name]['sha256']==row.get('sha256'):continue
        source=(frozen/name).read_bytes() if name in data['files'] else b'';target=expected.get(name)
        if target is None:target=(working/name).read_bytes()
        if (name in data['files'] and repository_cache.digest(source)!=row['sha256']) or repository_cache.digest(target)!=snapshot[name]['sha256']:
            raise ValueError('Partial files changed while staging')
        if xml_compare.file_equal(name,source,target):continue
        if not owned or not owned<=selected:raise ValueError('Changed partial file belongs to an unselected owner: '+name)
        keys=file_records.get(name,[])
        if len(keys)!=1:raise ValueError('Partial file has no unique native record: '+name)
        key=keys[0];oid=data['entries'][key]['owner_id'];definition=data['objects'][oid]['definition']
        if definition is None:
            option=opaque_root_option(root_routes,key,name)
            if option is None:
                raise ValueError('Partial file requires the source configuration declaration: '+name)
        elif key==oid and name==definition['path']:
            node=partial.metadata(working/name,oid,snapshot[name]['sha256'])
            if node.tag!=records[oid]['node'].tag:raise ValueError('Partial compilation cannot change metadata class')
            original=records[oid]['node']
            inline_changes(original,node)
            option='--common-module-xml' if definition['kind']=='CommonModule' else '--metadata-xml'
        elif data.get('vendor_support',{}).get(name)==key:
            option='bootstrap-resource'
        else:
            role=native_streams.roles(definition['kind'],oid,[key],owners)[key]
            if role=='module' and name.endswith('.bsl'):
                option='--module'
            elif role=='managed-form' and name.endswith('/Ext/Form.xml'):option='--form-xml'
            elif role=='managed-form' and name.endswith('/Ext/Form/Module.bsl'):
                if len(target)>limits.get('module_bytes'):raise ValueError('Partial module exceeds module_bytes')
                option='cf-load-form-module'
            elif role=='command-interface' and name.endswith('.xml'):option='--command-interface'
            elif native_streams.bootstrap_route(owners,key) is not None:option='bootstrap-resource'
            else:raise ValueError('ibcmd overlay has no source route for partial file: '+name+' ('+role+')')
        if option=='--module' and len(target)>limits.get('module_bytes'):
            raise ValueError('Partial module exceeds module_bytes')
        routes=arguments.setdefault(key,[])
        if routes and not (option in ('bootstrap-resource','bootstrap-root-resource') and all(row[0]==option for row in routes)) and (len(routes)!=1 or {option,routes[0][0]}!={'--form-xml','cf-load-form-module'}):
            raise ValueError('Several edited files need one native record compiler: '+key)
        routes.append((option,name,target))
        changed.append(name)
    for name,key in resources['omitted'].items():
        if data['entries'][key]['owner_id'] not in selected:raise ValueError('Changed partial file belongs to an unselected owner: '+name)
        changed.append(name)
        if key not in arguments:
            primary=resources['routes'][key]['path']
            arguments[key]=[(root_routes.get(key,{}).get('option','bootstrap-resource'),primary,expected[primary])]
    return snapshot,arguments,expected,sorted(changed)


def verify_export(report,directory,output,entries,data,selected,expected,routed,*,cleared=None,selected_records=(),root_routes=None):
    if (report.get('schema_version')!=1 or report.get('command')!='export'
            or Path(report.get('input','')).resolve()!=output.resolve()
            or Path(report.get('output_dir','')).resolve()!=directory.resolve()):
        raise ValueError('Partial compiler export belongs to another CF or directory')
    storage=report.get('export',{}).get('storage',{});rows=storage.get('entries')
    if storage.get('schema_version')!=1 or not isinstance(rows,list):raise ValueError('Missing partial compiler storage report')
    found={};counts=dict(supported=0,opaque=0,failed=0);actual=set();unrepresented=set()
    protected={key:name for name,key in data.get('vendor_support',{}).items()}
    support_paths=set(protected.values())
    def selected_output(key):
        if key in protected:return False
        source=data['entries'][key]
        return (source['owner_id'] in selected or key in selected_records) and (key in routed or source['status']=='supported' and bool(source['outputs']))
    for row in rows:
        key=row.get('logical_key');status=row.get('disposition');paths=row.get('outputs')
        if (key not in entries or key in found or row.get('logical_name')!=key or row.get('part_count')!=1
                or status not in counts or not isinstance(paths,list) or len(paths)!=len(set(paths))):
            raise ValueError('Partial compiler export record inventory mismatch')
        for name in paths:
            partial.relative(name);path=directory/name
            if path.is_symlink() or directory.resolve() not in path.resolve().parents or not path.is_file():
                raise ValueError('Missing or unsafe partial compiler output: '+name)
        found[key]=row;counts[status]+=1
        if key in protected:
            if status!='supported' or paths!=[protected[key]]:
                raise ValueError('Compiler changed vendor support file ownership: '+key)
            if protected[key] in expected:
                if data['entries'][key]['owner_id'] not in selected:
                    raise ValueError('Unselected vendor support replacement: '+key)
                actual.add(protected[key])
            continue
        if support_paths.intersection(paths):
            raise ValueError('Compiler changed vendor support file ownership: '+key)
        if selected_output(key):
            if status!='supported' or not paths:unrepresented.add(key)
            actual.update(paths)
    errors=report.get('errors')
    if (set(found)!=set(entries) or storage.get('logical_entries')!=len(entries)
            or storage.get('physical_entries')!=len(entries) or any(storage.get(k)!=v for k,v in counts.items())
            or not isinstance(report.get('ok'),bool) or report['ok']!=(counts['failed']==0)
            or not isinstance(errors,list) or bool(errors)!=(counts['failed']!=0)
            or any(not isinstance(row,dict) or row.get('code')!='entry_export_failed' for row in errors)):
        raise ValueError('Incomplete or inconsistent partial compiler export')
    physical={path.relative_to(directory).as_posix() for path in export.export_paths(directory)}-{'.ibcmd/index.tsv'}
    if report.get('export',{}).get('files_written')!=len(physical):raise ValueError('Partial compiler physical file inventory differs from report')
    def read_output(name):
        path=directory/name
        if path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Oversized partial compiler output')
        return path.read_bytes()
    expanded=export_coverage.companion_outputs({key:row['outputs'] for key,row in found.items() if row['disposition']=='supported'},physical,read_output)
    for key,paths in expanded.items():
        found[key]['outputs']=paths
        if selected_output(key):actual.update(paths)
    omitted=partial_form_files.omitted_modules(output,data,expected,actual)
    if cleared:omitted.update(partial_resource_files.omitted_resources(entries,expected,actual,cleared))
    empty_proofs={}
    if root_routes is None and data.get('root_id') in selected:
        root_routes=partial_resource_files.opaque_root_routes(data)
    omitted.update(partial_resource_files.empty_omissions(output,entries,data,selected,expected,actual|omitted,
        proofs=empty_proofs,root_routes=root_routes))
    for key in unrepresented:
        if key not in empty_proofs or not set(data['entries'][key]['outputs'])<=empty_proofs[key]:
            raise ValueError('Compiler failed to represent selected owner record: '+key)
    if actual|omitted!=set(expected):
        missing=sorted(set(expected)-actual-omitted);extra=sorted((actual|omitted)-set(expected))
        raise ValueError('Compiler changed selected owner file inventory; missing='+repr(missing[:5])+'; extra='+repr(extra[:5]))
    for name,target in expected.items():
        if name in omitted:continue
        path=directory/name
        if path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Oversized partial compiler output')
        if not xml_compare.file_equal(name,target,path.read_bytes()):
            raise ValueError('Compiled partial owner differs from whole target file: '+name)
    return omitted


def changed_owners(data,frozen,working,*,snapshot=None):
    """Infer owners from edited whole files; sparse absence is never deletion."""
    if snapshot is None:snapshot=partial_resource_files.scan_working(data,frozen,working)
    resources=partial_resource_files.resolve(data,frozen,snapshot)
    files=resources['files']
    selected={data['entries'][key]['owner_id'] for key in resources['omitted'].values()}
    for name,current in snapshot.items():
        if name=='ConfigDumpInfo.xml':continue
        row=files[name]
        if current['sha256']==row.get('sha256'):continue
        source=frozen_file(frozen,name,row).read_bytes() if name in data['files'] else b'';target=(working/name).read_bytes()
        if repository_cache.digest(target)!=current['sha256']:raise ValueError('Partial files changed while selecting owners')
        if xml_compare.file_equal(name,source,target):continue
        owners=row['owner_ids']
        if len(owners)!=1 or owners[0] not in data['objects']:raise ValueError('Changed partial file has no unique owner: '+name)
        selected.add(owners[0])
    return sorted(selected),snapshot


def plan_xml(request):return compile_xml(request,plan_only=True)


def compiler_export(compiler,source,directory,platform,*,indexed=False):
    """An opaque/failed unselected entry does not erase the checked report."""
    # The intermediate cf load must receive exactly the compiler's indexed tree.
    return compiler.export_configuration(source,directory,platform,allow_partial=True,indexed=indexed,
                                         recover_configuration_assets=not indexed)


def bootstrap_bodies(data,frozen,selected,submitted):
    """Resource-only owners are context; their native definitions are never replaced."""
    result=set()
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        name=definition['path']
        source=frozen_file(frozen,name,data['files'][name]).read_bytes()
        if not xml_compare.file_equal(name,source,submitted[name]):result.add(oid)
    return result


def resource_bootstrap(arguments):
    return any(row[0]=='bootstrap-resource' for routes in arguments.values() for row in routes)


def metadata_bootstrap(arguments):
    """Whole declarations permit a verified fallback to the common constructor."""
    return any(row[0] in ('--metadata-xml','--common-module-xml') for routes in arguments.values() for row in routes)


def resource_records(data,frozen,names):
    """Infer bootstrap-only resource deltas independently of saved route labels."""
    owners={data['entries'][name]['owner_id'] for name in names if name in data['entries'] and name!=data['entries'][name]['owner_id']}
    records={}
    for oid in owners:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        path=definition['path'];node=partial.metadata(frozen_file(frozen,path,data['files'][path]),oid)
        records[oid]=dict(id=oid,**definition,node=node)
    assets=native_streams.asset_owners(records);result=set()
    for name in names:
        rule=native_streams.bootstrap_route(assets,name)
        if rule is not None and rule['codec'] not in ('Module','ManagedForm','CommandInterface'):result.add(name)
    return result


def install_bootstrap_records(source,output,updates,service,entries):
    if updates.pop('root')!=service['root']:raise ValueError('Bootstrap compiler changed configuration root')
    built_versions=repository_cache.versions(updates.pop('versions'))
    versions=repository_cache.versions(service['versions'])
    for name in updates:
        if name not in built_versions:raise ValueError('Bootstrap compiler omitted a changed record version')
        versions[name]=built_versions[name]
    updates['versions']=native.text_bytes([[native.atom(1),native.atom(len(versions))]+[
        atom for name,value in sorted(versions.items()) for atom in (native.atom(name,True),native.atom(value))]])
    ibcmd_backend.replace_records(source,output,updates,expected_source=entries)


def compile_root_resources(compiler,source,output,platform,data,frozen,keys,expected,entries):
    import object_resources
    root=data['root_id']
    routes=partial_resource_files.root_resource_routes(data)
    files={name:raw for name,raw in expected.items() if any(object_resources.matches(routes[key],name) for key in keys)}
    service=ibcmd_backend.read_records(source,{'root','versions',root})
    directory=output.parent/'root-resources'
    codecs={routes[key]['codec'] for key in keys}
    with_dependencies=bool(codecs&{'HomePageWorkArea','CommandInterface'})
    bootstrap_context.write_root_resource_context(directory,data,frozen,service[root],platform,files,
                                                  with_dependencies=with_dependencies,
                                                  project_subsystems='CommandInterface' in codecs)
    candidate=output.parent/'root-resources.cf'
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    updates=ibcmd_backend.read_records(candidate,keys|{'root','versions'})
    install_bootstrap_records(source,output,updates,service,entries)


def compile_bootstrap(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries):
    """Compile complete XML with stock bootstrap; splice only reviewed records.

    overlay/load do not create inline collections in ibcmd 0.4.1. Bootstrap
    owns application serialization. Unselected compressed source records and
    service headers survive without decoding or trusting bootstrap defaults.
    """
    directory=output.parent/'inline-source'
    bodies=bootstrap_bodies(data,frozen,selected,expected)
    files,context=bootstrap_context.build_for_cf(data,frozen,bodies,expected,source,platform,owners=selected,preserve_children=bodies)
    from export_snapshot import write_files
    write_files(directory,files,exclusive=True)
    candidate=output.parent/'inline-built.cf'
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    candidate_entries,_=ibcmd_backend.record_fingerprints(candidate)
    identities=set(selected)
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        name=definition['path']
        node=partial.metadata(directory/name,oid)
        identities.update(node.get('uuid') for node in node.iter() if node.get('uuid'))
    if any(name.split('.',1)[0] in identities for name in candidate_entries.keys()-entries.keys()):
        raise ValueError('Partial inline changes need new native stream inventory preparation')
    updates=ibcmd_backend.read_records(candidate,set(arguments)|{'root','versions'})
    service=ibcmd_backend.read_records(source,{'root','versions'}|bodies)
    preserved={}
    for oid in sorted(bodies):
        children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
        updates[oid],preserved[oid]=native_collections.preserve(service[oid],updates[oid],oid,
            data['objects'][oid]['definition']['kind'],platform,children)
    if bodies:context['native_collections']=preserved
    install_bootstrap_records(source,output,updates,service,entries)
    return context


def compile_records(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries,*,bootstrap=False):
    """Stock codecs compile form layout and embedded BSL into the same row.

    cf overlay has no form-module input. Its ordinary --module writer cannot
    be used for an embedded form module. cf load's indexed module-only route
    retains the native form layout; a final independent export checks both.
    """
    if bootstrap:return compile_bootstrap(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries)
    root_keys={key for key,routes in arguments.items() if all(row[0]=='bootstrap-root-resource' for row in routes)}
    current=source
    if root_keys:
        arguments={key:routes for key,routes in arguments.items() if key not in root_keys}
        current=output.parent/'root-resources-overlay.cf' if arguments else output
        compile_root_resources(compiler,source,current,platform,data,frozen,root_keys,expected,entries)
        if not arguments:return None
    staged=output.parent/'selected';staged.mkdir();args=[];modules=[]
    for key,routes in sorted(arguments.items()):
        for option,name,raw in routes:
            if option=='cf-load-form-module':modules.append((name,raw));continue
            path=staged/(str(len(args))+Path(name).suffix);path.write_bytes(raw)
            args.extend([option,key+'='+str(path)])
    if args:
        overlaid=output.parent/'overlay.cf' if modules else output
        compiler.execute('cf','overlay',current,overlaid,'--platform',platform,*args)
        current=overlaid
    if modules:
        # An omitted file is an empty module only when the native source slot
        # proves it. Never overwrite an unrepresented nonempty source module.
        partial_form_files.omitted_modules(source,data,{name:b'' for name,_ in modules if name not in data['files']},set())
        directory=output.parent/'form-module-source'
        report=compiler_export(compiler,current,directory,platform,indexed=True)
        previous=dict(expected)
        for name,_ in modules:
            if name in data['files']:previous[name]=frozen_file(frozen,name,data['files'][name]).read_bytes()
            else:previous.pop(name,None)
        verify_export(report,directory,current,entries,data,selected,previous,set(arguments))
        for name,raw in modules:
            path=directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        compiler.execute('cf','load',directory,output,'--base',current,'--platform',platform)


def compile_xml(request,*,plan_only=False):
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        basis=baseline.read(cache.directory)
        if basis.get('kind')!='partial' or basis['baseline_id']!=request['baseline_id']:
            raise ValueError('Active partial baseline changed')
        state,cf=cache.load_state()
        source_stamp=stamp(cf)
        if (state['generation'],state['cf_sha256'])!=(basis['cache_generation'],basis['cf_sha256']):
            raise ValueError('Partial baseline requires its original cache generation')
        folder=Path(basis['manifest_file']).parent;frozen=folder/'xml';working=Path(basis['working_directory'])
        if (working/partial.MARKER).is_symlink() or (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():
            raise ValueError('Working directory belongs to another partial baseline')
        data=partial.verify(folder,basis)
        import partial_structure,root_registration_edits
        raw_snapshot=partial_resource_files.scan_inputs(data,frozen,working);ignored=partial_resource_files.empty_new_files(data,frozen,working,raw_snapshot)
        root_file=root_registration_edits.PLAN_FILE;root_edit=None
        if root_file in raw_snapshot:
            raw=frozen_file(working,root_file,raw_snapshot.pop(root_file)).read_bytes()
            changes=root_registration_edits.read(data,cf,basis['platform'],raw)
            if changes:root_edit=(raw,changes)
        structure_snapshot={name:row for name,row in raw_snapshot.items() if name not in ignored}
        structure=partial_structure.discover(data,frozen,working,structure_snapshot,root_edit=root_edit,source=cf,platform=basis['platform'])
        dependent,root_retargets=partial_resource_files.retargeted_owners(data,frozen,working,structure_snapshot,structure,cf,basis['platform'])
        if root_retargets or dependent and (structure is None or not dependent<=set(structure['plan']['object_ids'])):
            structure=partial_structure.discover(data,frozen,working,structure_snapshot,additional_owners=dependent,
                root_edit=root_edit,root_retargets=root_retargets,source=cf,platform=basis['platform'])
        if structure is not None:
            import partial_structure_compilation
            if ignored:structure['ignored_empty_files']=sorted(ignored)
            return partial_structure_compilation.run(request,basis,state,cf,data,frozen,working,structure_snapshot,structure,plan_only=plan_only)
        structure_snapshot.pop(partial_resource_files.ROOT_RESOURCE_PLAN,None)
        if 'object_ids' in request:
            wanted=request['object_ids']
            if not isinstance(wanted,list):raise ValueError('Select partial object_ids')
            snapshot,arguments,expected,changed_files=sources(data,frozen,working,wanted,snapshot=structure_snapshot)
        else:
            wanted,snapshot=changed_owners(data,frozen,working,snapshot=structure_snapshot)
            arguments={};expected={};changed_files=[]
            if wanted:
                checked,arguments,expected,changed_files=sources(data,frozen,working,wanted)
                if checked!=snapshot:raise ValueError('Partial files changed while selecting owners')
        resources=resource_bootstrap(arguments);metadata=metadata_bootstrap(arguments)
        options_used={row[0] for routes in arguments.values() for row in routes}
        compiler_name=('ibcmd-bootstrap-resources' if resources else
            'ibcmd-bootstrap-root-resources' if 'bootstrap-root-resource' in options_used else
            'ibcmd-overlay+form-modules' if 'cf-load-form-module' in options_used else 'ibcmd-overlay')
        result=dict(schema=1,kind='partial-compilation-plan' if plan_only else 'partial-compilation',compilation_only=True,baseline_id=basis['baseline_id'],repository_id=basis['repository_id'],
                    repository_version=basis['repository_version'],source_cf_sha256=basis['cf_sha256'],
                    cache_generation=state['generation'],platform=basis['platform'],compiler=compiler_name,object_ids=sorted(wanted),
                    changed_files=changed_files,deleted_files=sorted(set(changed_files)-expected.keys()),captured=False,committed=False,has_changes=bool(arguments))
        if ignored:result['ignored_empty_files']=sorted(ignored)
        missing_modules=partial_form_files.unmaterialized_modules(data,snapshot)
        if missing_modules:result['unmaterialized_form_modules']=missing_modules
        result['source_objects']={oid:state['objects'][oid] for oid in sorted(wanted)}
        edits={}
        for oid in wanted:
            definition=data['objects'][oid]['definition']
            if definition is None:continue
            name=definition['path']
            if name not in changed_files:continue
            change=inline_changes(partial.metadata(frozen/name,oid),partial.metadata(working/name,oid))
            if any(key.split('.',1)[0] in change['removed'] for key in state['objects'][oid]['externals']):
                raise ValueError('Partial inline deletion needs native stream topology preparation')
            if any(change.values()):edits[oid]=change
        if edits:result['inline_changes']=edits
        if edits and not resources:result['compiler']='ibcmd-bootstrap-inline'
        state_path=cf.parent/'repository-state.json'
        result['source_state_sha256']=limits.file_digest(state_path)
        if plan_only:
            required=set(wanted)
            for oid in wanted:
                definition=data['objects'][oid]['definition']
                if definition is not None and definition['kind'].endswith('Form'):required.add(data['objects'][oid]['parent_id'])
            result.update(snapshot_ids=sorted(required),external_snapshot_ids=sorted({data['entries'][key]['owner_id'] for key in arguments if key!=data['entries'][key]['owner_id']}),
                          routed_records=[dict(name=key,owner_id=data['entries'][key]['owner_id'],option=row[0],path=row[1])
                                          for key,routes in sorted(arguments.items()) for row in routes])
        if plan_only or not arguments:
            if partial_resource_files.scan_working(data,frozen,working)!=snapshot:raise ValueError('Partial working files changed during planning')
            return result
        destination=Path(request['output_directory']).resolve()
        if destination.exists() or destination.is_symlink():raise ValueError('Compilation output directory must be new')
        for protected in (cache.directory,working):
            if destination==protected or protected in destination.parents or destination in protected.parents:
                raise ValueError('Compilation output overlaps cache or working files')
        before,service=ibcmd_backend.record_fingerprints(cf)
        if set(before)!=set(data['entries']):raise ValueError('Source CF inventory differs from partial coverage')
        old_versions=repository_cache.versions(service['versions'])
        options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
        root_routes=partial_resource_files.root_resource_routes(data)
        commands={key:root_routes[key]['path'] for key,routes in arguments.items()
                  if key in root_routes and any(row[0]=='--command-interface' for row in routes)}
        forms={key:path for key,routes in arguments.items() for option,path,_ in routes if option=='--form-xml'}
        with ibcmd_backend.Compiler(options) as compiler:
            first_error=None;retry=None
            for attempt in range(2):
                attempt_dir=compiler.work/('retry' if attempt else 'initial');attempt_dir.mkdir()
                output=attempt_dir/'compiled.cf'
                routed=arguments
                if retry=='root command interface':
                    routed={key:[('bootstrap-root-resource',path,raw) for _,path,raw in routes] if key in commands else routes
                            for key,routes in arguments.items()}
                try:
                    context=compile_records(compiler,cf,output,basis['platform'],routed,data,set(wanted),expected,frozen,before,
                                            bootstrap=bool(edits) or resources or retry in ('metadata','form'))
                    output_stamp=stamp(output)
                    after,new_service=ibcmd_backend.record_fingerprints(output)
                    if set(after)!=set(before):raise ValueError('Compiler changed partial CF record inventory')
                    changed={name for name in before if before[name]!=after[name]}
                    if changed-set(arguments)-{'versions'}:raise ValueError('Compiler changed unselected native CF records')
                    new_versions=repository_cache.versions(new_service['versions'])
                    if set(old_versions)!=set(new_versions) or any(old_versions[k]!=new_versions[k] for k in old_versions.keys()-arguments.keys()-repository_cache.SERVICE-{''}):
                        raise ValueError('Compiler changed unselected CF versions')
                    exported=attempt_dir/'exported'
                    report=compiler_export(compiler,output,exported,basis['platform'])
                    omitted=verify_export(report,exported,output,after,data,set(wanted),expected,set(arguments))
                except ValueError as error:
                    mismatch='Compiled partial owner differs from whole target file: '
                    reason=str(error)
                    if not attempt and not edits and not resources:
                        lost_command=(reason.removeprefix(mismatch) in commands.values()
                                      or reason.removeprefix('Compiler failed to represent selected owner record: ') in commands)
                        if lost_command or (
                                isinstance(error,ibcmd_backend.CompilationRejected) and 'overlay_failed' in error.codes
                                and any(key in reason for key in commands)):
                            retry='root command interface'
                        elif (reason.removeprefix(mismatch) in forms.values()
                              or reason.removeprefix('Compiler failed to represent selected owner record: ') in forms
                              or (isinstance(error,ibcmd_backend.CompilationRejected) and 'overlay_failed' in error.codes
                                  and any(key in reason for key in forms))):
                            retry='form'
                        elif metadata and (isinstance(error,ibcmd_backend.CompilationRejected) or reason.startswith(mismatch)):
                            retry='metadata'
                        if retry is not None:
                            first_error=error
                            continue
                    if first_error is not None:
                        raise ValueError(str(first_error)+'; '+retry+' bootstrap also failed: '+reason) from error
                    raise
                if context is not None:result['compilation_context']=context
                if retry=='root command interface':result['compiler']='ibcmd-bootstrap-root-resources'
                elif retry=='form':result['compiler']='ibcmd-bootstrap-form'
                elif retry=='metadata':result['compiler']='ibcmd-bootstrap-metadata'
                break
            if omitted:result['omitted_empty_files']=sorted(omitted)
            if partial_resource_files.scan_working(data,frozen,working)!=snapshot or limits.file_digest(cf)!=basis['cf_sha256']:
                raise ValueError('Partial source or working files changed during compilation')
            if stamp(cf)!=source_stamp or stamp(output)!=output_stamp:raise ValueError('Partial CF changed during compilation')
            for name in expected:
                if name not in data['files']:continue
                if limits.file_digest(frozen/name)!=data['files'][name]['sha256']:raise ValueError('Frozen partial source changed')
            partial.verify(folder,basis)
            if (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():raise ValueError('Partial working marker changed')
            result.update(has_changes=bool(changed-{'versions'}),changed_records=sorted(changed-{'versions'}),
                          preserved_records=len(before)-len(changed),compiled_cf_sha256=limits.file_digest(output))
            if not result['has_changes']:return result
            difference=''.join(object_changes.file_diff((frozen/name).read_bytes() if name in data['files'] else b'',
                expected.get(name,b''),name) for name in changed_files)
            return publish(result,output,expected,partial_resource_files.resolve(data,frozen,expected)['files'],difference,destination)
