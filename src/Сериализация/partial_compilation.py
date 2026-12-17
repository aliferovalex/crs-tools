"""Compile materialized whole files over a complete immutable CF.

This local artifact is not a repository packet or a promoted baseline. Sparse
absence never deletes data. ibcmd compiles whole selected files; structural
changes use a verified bootstrap context and preserve unselected packed rows.
"""
from frozen_inputs import frozen_bytes, frozen_file, relative as relative_path
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import uuid

import cf_records, ibcmd_backend
import configuration_export as export
import native_streams
import partial_vendor_support
import native_metadata as native
import partial_cf
import partial_baseline as partial
import repository_baseline as baseline
import repository_cache
import resource_limits as limits
import xml_compare
import xml_namespaces
import object_changes
import partial_form_files
import partial_resource_files
import bootstrap_context
import calculation_register_search
import native_collections
import export_coverage
import commit_json


def compilation_destination(output,cache,working):
    destination=Path(output).resolve()
    if destination.exists() or destination.is_symlink():
        raise ValueError('Compilation output directory must be new')
    for protected in (cache,working):
        if destination==protected or protected in destination.parents or destination in protected.parents:
            raise ValueError('Compilation output overlaps cache or working files')
    return destination


def source_inventory(source,data):
    before,service=cf_records.record_fingerprints(source)
    if set(before)!=set(data['entries']):
        raise ValueError('Source CF inventory differs from partial coverage')
    return before,service


def stamp(path):
    value=path.stat()
    return value.st_size,value.st_mtime_ns,value.st_ino


def projection_proofs(files):
    return {name:dict(bytes=len(raw),sha256=repository_cache.digest(raw)) for name,raw in sorted(files.items())}


def unprojected_files(directory,review):
    import reference_name_projection

    proofs=review.get('projected_reference_files',{})
    if not isinstance(proofs,dict) or any(
            name not in review['submitted_files'] or not reference_name_projection.accepts(name)
            for name in proofs):
        raise ValueError('Invalid projected partial file scope')
    if not proofs:return {}
    root=directory/'unprojected'
    if partial.scan(root)!=proofs:raise ValueError('Original projected partial files changed')
    return {name:frozen_bytes(root,name,row) for name,row in proofs.items()}


def publish(result,output,expected,file_rows,difference,destination,*,attachments=None,unprojected=None):
    """Publish a checked CF and exact whole-file inputs as one local artifact."""
    output_stamp=stamp(output);diff_bytes=difference.encode('utf-8')
    result.update(diff_sha256=repository_cache.digest(diff_bytes),compiled_cf_sha256=limits.file_digest(output))
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.parent/('.crs-compile-'+uuid.uuid4().hex);temporary.mkdir()
    try:
        shutil.copyfile(output,temporary/'compiled.cf')
        for name,path in (attachments or {}).items():
            if relative_path(name)!=name or '/' in name:raise ValueError('Unsafe compilation proof attachment')
            checksum=limits.file_digest(path);shutil.copyfile(path,temporary/name)
            if limits.file_digest(temporary/name)!=checksum:raise ValueError('Compilation proof copy checksum mismatch')
        if limits.file_digest(temporary/'compiled.cf')!=result['compiled_cf_sha256']:raise ValueError('Compiled CF copy checksum mismatch')
        if stamp(output)!=output_stamp:raise ValueError('Compiled CF changed before publication')
        (temporary/'changes.diff').write_bytes(diff_bytes)
        result['submitted_files']={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=file_rows[name]['owner_ids'])
                                   for name,raw in expected.items()}
        from export_snapshot import write_files
        write_files(temporary/'submitted',expected,exclusive=True)
        if unprojected:
            result['projected_reference_files']=projection_proofs(unprojected)
            write_files(temporary/'unprojected',unprojected,exclusive=True)
        review_sha256=commit_json.write_document(temporary/'review.json',result)
        temporary.rename(destination)
    finally:
        if temporary.exists():
            if temporary.is_symlink() or temporary.resolve().parent!=destination.parent:raise ValueError('Unsafe temporary compilation directory')
            shutil.rmtree(temporary)
    return dict(result,compiled_cf=str(destination/'compiled.cf'),review_file=str(destination/'review.json'),
                review_sha256=review_sha256,diff_file=str(destination/'changes.diff'))


def unchanged_metadata(data,frozen,submitted,selected):
    """Preservation candidates; callers separately check retired native links."""
    result=set()
    for oid in selected:
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is None:continue
        name=definition['path'];row=data['files'].get(name)
        if row is not None and name in submitted and xml_compare.file_equal(name,frozen_bytes(frozen,name,row),submitted[name]):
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


def opaque_resource_option(routes,key,name):
    route=routes.get(key)
    if route is None:return None
    if route['path']==name:return route['option']
    if route['option'] in ('bootstrap-root-resource','bootstrap-opaque-help'):
        import object_resources
        if object_resources.matches(route,name):return route['option']
    return None


def metadata_overlay_option(kind):
    return '--common-module-xml' if kind=='CommonModule' else '--metadata-xml'


def sources(data,frozen,working,wanted,*,snapshot=None,aliases=None,originals=None,verified_targets=None):
    """Bind files to the frozen exporter ownership report.

    Only artifact binding supplies verified_targets, read from the same manifest
    in this pass. Working tree inputs always require their own fresh digest.
    """
    if any(not isinstance(oid,str) for oid in wanted):raise ValueError('Select partial object_ids as UUID strings')
    selected=set(wanted)
    if not selected or len(selected)!=len(wanted) or not selected<=data['objects'].keys():
        raise ValueError('Select unique existing partial object_ids')
    help_routes=partial_resource_files.opaque_help_routes(data,selected)
    module_routes=partial_form_files.opaque_routes(data,selected)
    opaque_owners={route['owner_id'] for route in (*help_routes.values(),*module_routes.values())}
    if any(data['objects'][oid]['definition'] is None and oid!=data['root_id'] and oid not in opaque_owners for oid in selected):
        raise ValueError('Partial XML compilation requires a source metadata definition')
    if snapshot is None:snapshot=partial_resource_files.scan_working(data,frozen,working)
    snapshot=partial_vendor_support.editable_snapshot(data,snapshot,working,frozen=frozen)
    aliases=aliases or {}
    originals=originals or {}
    opaque_routes=partial_resource_files.opaque_root_routes(data)|help_routes
    def needs_comparison(name,proof):
        return name in snapshot and (name in originals or snapshot[name]['sha256']!=proof.get('sha256'))

    records={}
    compared_sources={}
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        path=definition['path']
        proof=data['files'][path]
        raw=frozen_bytes(frozen,path,proof)
        records[oid]=dict(id=oid,**definition,node=partial.metadata_xml(raw,oid))
        if needs_comparison(path,proof):
            compared_sources[path]=raw
    routes=partial_resource_files.source_routes(data,frozen,snapshot,records)
    resources=partial_resource_files.resolve(data,frozen,snapshot,target_routes=routes)
    files=resources['files']
    verified_paths={record['path'] for record in records.values()}
    owners=native_streams.asset_owners(records)
    file_records={}
    for key,entry in data['entries'].items():
        if entry['owner_id'] in selected:
            for name in entry['outputs']:file_records.setdefault(name,[]).append(key)
    for name,key in resources['bindings'].items():file_records[name]=[key]
    form_modules=partial_form_files.modules(data)
    for name,(_,key) in form_modules.items():
        if name in snapshot and name not in data['files']:file_records[name]=[key]
    companions=partial_form_files.frozen_form_companions(data,frozen,snapshot,selected,form_modules)
    companions.update(partial_resource_files.frozen_resource_companions(data,frozen,snapshot,selected,files,known=records))
    changed=[];arguments={};expected={};edits={}
    for name,row in files.items():
        # Dump info is a service version map, never submitted application data.
        # A successful baseline promotion leaves working application files alone,
        # so its old dump info may legitimately lag behind the frozen basis.
        if name=='ConfigDumpInfo.xml' or name in data.get('vendor_support',{}) and name not in snapshot:continue
        owned=set(row['owner_ids'])
        if name in aliases:
            if owned & selected:expected[name]=aliases[name]
            continue
        compare=needs_comparison(name,row)
        if owned & selected:
            if owned-selected or len(owned)!=1:raise ValueError('Selected partial file has shared ownership: '+name)
            if name not in snapshot:
                if name in companions:
                    expected[name]=companions[name][1]
                    continue
                if name in form_modules:
                    raise ValueError('Materialize the existing form module or create an empty Module.bsl to clear it; sparse absence does not delete: '+name)
                raise ValueError('Materialize every selected owner file before compilation: '+name)
            if not compare and name in data['files'] and name not in verified_paths:frozen_file(frozen,name,row)
        elif not compare:continue
        if verified_targets is None:
            target=(working/name).read_bytes()
            if repository_cache.digest(target)!=snapshot[name]['sha256']:
                raise ValueError('Partial files changed while staging')
        else:
            target=verified_targets[name]
        if owned & selected:expected[name]=target
        if not compare:continue
        source=compared_sources.pop(name,None)
        if source is None:source=frozen_bytes(frozen,name,row) if name in data['files'] else b''
        if xml_compare.file_equal(name,source,originals.get(name,target)):continue
        if not owned or not owned<=selected:raise ValueError('Changed partial file belongs to an unselected owner: '+name)
        keys=file_records.get(name,[])
        if len(keys)!=1:raise ValueError('Partial file has no unique native record: '+name)
        key=keys[0];oid=data['entries'][key]['owner_id'];definition=data['objects'][oid]['definition']
        if definition is None:
            route=module_routes.get(key)
            if route and name==route['path']:
                partial_form_files.layout_dependencies(source,target)
                option=partial_form_files.OPAQUE_LAYOUT_OPTION
            elif route and name==route['module']:
                option=partial_form_files.OPAQUE_MODULE_OPTION
            else:
                option=opaque_resource_option(opaque_routes,key,name)
            if option is None:
                required='configuration' if oid==data['root_id'] else 'metadata'
                raise ValueError('Partial file requires the source '+required+' declaration: '+name)
        elif key==oid and name==definition['path']:
            node=partial.metadata_xml(target,oid)
            if node.tag!=records[oid]['node'].tag:raise ValueError('Partial compilation cannot change metadata class')
            change=inline_changes(records[oid]['node'],node)
            if any(change.values()):edits[oid]=change
            option=metadata_overlay_option(definition['kind'])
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
        if option in ('--module',partial_form_files.OPAQUE_MODULE_OPTION) and len(target)>limits.get('module_bytes'):
            raise ValueError('Partial module exceeds module_bytes')
        routes=arguments.setdefault(key,[])
        compatible=({'--form-xml','cf-load-form-module'},
                    {partial_form_files.OPAQUE_LAYOUT_OPTION,partial_form_files.OPAQUE_MODULE_OPTION})
        if routes and not (option in ('bootstrap-resource','bootstrap-root-resource','bootstrap-opaque-help') and all(row[0]==option for row in routes)) and (len(routes)!=1 or {option,routes[0][0]} not in compatible):
            raise ValueError('Several edited files need one native record compiler: '+key)
        routes.append((option,name,target))
        changed.append(name)
    for name,key in resources['omitted'].items():
        if data['entries'][key]['owner_id'] not in selected:raise ValueError('Changed partial file belongs to an unselected owner: '+name)
        changed.append(name)
        if key not in arguments:
            primary=resources['routes'][key]['path']
            arguments[key]=[(opaque_routes.get(key,{}).get('option','bootstrap-resource'),primary,expected[primary])]
    return snapshot,arguments,expected,sorted(changed),edits


def verify_export(report,directory,output,entries,data,selected,expected,routed,*,platform,cleared=None,selected_records=(),root_routes=None,help_routes=None,retained_records=(),verified_types=None):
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
        if key in protected or key in retained_records:return False
        source=data['entries'][key]
        return (source['owner_id'] in selected or key in selected_records) and (key in routed or source['status']=='supported' and bool(source['outputs']))
    for row in rows:
        key=row.get('logical_key');status=row.get('disposition');paths=row.get('outputs')
        if (key not in entries or key in found or row.get('logical_name')!=key or row.get('part_count')!=1
                or status not in counts or not isinstance(paths,list) or len(paths)!=len(set(paths))):
            raise ValueError('Partial compiler export record inventory mismatch')
        for name in paths:
            relative_path(name);path=directory/name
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
    if help_routes is None:help_routes=partial_resource_files.opaque_help_routes(data,selected)
    if help_routes:
        import object_resources
        for key in routed & help_routes.keys():
            bundle={name for name in expected if object_resources.matches(help_routes[key],name)}
            if set(found[key]['outputs'])!=bundle:
                raise ValueError('Compiled Help output differs from the selected bundle: '+key)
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
    registers={definition['path']:(oid,definition['name']) for oid in selected
               if (definition:=data['objects'][oid]['definition']) and definition['kind']=='CalculationRegister'
               and definition['path'] in expected}
    native_registers=cf_records.read_records(output,{oid for oid,_ in registers.values()}) if registers else {}
    functions={definition['path']:oid for oid in selected
               if (definition:=data['objects'][oid]['definition']) and definition['kind']=='ExternalDataSource'}
    for name,target in expected.items():
        if name in omitted:continue
        path=directory/name
        if path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Oversized partial compiler output')
        raw=path.read_bytes()
        if name in registers:
            oid,title=registers[name]
            equal=calculation_register_search.matches_export(name,target,raw,native_registers[oid],platform,oid,title)
        else:
            equal=xml_compare.file_equal(name,target,raw)
        if not equal and name.endswith('/Ext/Form.xml') and b'TypeId' in raw and b'ExternalDataSource' in target:
            # A fragment can contain registered native providers with no exported XML.
            import external_form_types

            stream, = [key for key,row in found.items() if key.endswith('.0') and name in row['outputs']]
            root=data['root_id']
            providers=partial_cf.xml_providers(data,[target])
            image=cf_records.read_records(output,{'root',root,stream} | (providers & entries.keys()))
            cf_records.require_root(image['root'],root)
            restored=external_form_types.recover_addressed(raw,image[stream],image,root,platform)
            equal=xml_compare.file_equal(name,target,restored)
        if not equal and name in functions:
            import external_function_types

            oid=functions[name]
            aliases=report.get('crs_external_function_types',{})
            resolved={}
            def lookup(keys):
                resolved.update({key:aliases[key] for key in keys&aliases.keys()})
                return resolved
            equal=external_function_types.matches_legacy(name,target,raw,oid,
                lambda:cf_records.read_records(output,{oid})[oid],lookup)
            if equal and resolved and verified_types is not None:
                verified_types[oid]=resolved
        if not equal:
            raise ValueError('Compiled partial owner differs from whole target file: '+name)
    return omitted


def changed_owners(data,frozen,working,*,snapshot=None,aliases=()):
    """Infer owners from edited whole files; sparse absence is never deletion."""
    if snapshot is None:snapshot=partial_resource_files.scan_working(data,frozen,working)
    resources=partial_resource_files.resolve(data,frozen,snapshot)
    files=resources['files']
    selected={data['entries'][key]['owner_id'] for key in resources['omitted'].values()}
    for name,current in snapshot.items():
        if name=='ConfigDumpInfo.xml' or name in aliases:continue
        row=files[name]
        if current['sha256']==row.get('sha256'):continue
        source=frozen_bytes(frozen,name,row) if name in data['files'] else b'';target=(working/name).read_bytes()
        if repository_cache.digest(target)!=current['sha256']:raise ValueError('Partial files changed while selecting owners')
        if xml_compare.file_equal(name,source,target):continue
        owners=row['owner_ids']
        if len(owners)!=1 or owners[0] not in data['objects']:raise ValueError('Changed partial file has no unique owner: '+name)
        selected.add(owners[0])
    return sorted(selected),snapshot


def confirmed_search_aliases(data,frozen,working,snapshot,source,platform):
    """Use the verified source declaration when a working XML spelling means the same mode."""
    candidates={}
    for path,current in snapshot.items():
        if not path.startswith('CalculationRegisters/') or not path.endswith('.xml'):continue
        saved=data['files'].get(path)
        if not saved or len(saved['owner_ids'])!=1 or saved['sha256']==current['sha256']:continue
        oid,=saved['owner_ids']
        definition=data['objects'][oid]['definition']
        if not definition or definition['kind']!='CalculationRegister' or definition['path']!=path:continue
        before=frozen_bytes(frozen,path,saved)
        after=frozen_bytes(working,path,current)
        if calculation_register_search.equivalent_default(path,before,after,oid,definition['name']):
            candidates[oid]=path,definition['name'],before
    bodies=cf_records.read_records(source,set(candidates)) if candidates else {}
    return {path:before for oid,(path,name,before) in candidates.items()
            if calculation_register_search.from_native(bodies[oid],platform,oid,name)==calculation_register_search.DEFAULT}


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
        if definition is None or definition['path'] not in submitted:continue
        name=definition['path']
        source=frozen_bytes(frozen,name,data['files'][name])
        if not xml_compare.file_equal(name,source,submitted[name]):result.add(oid)
    return result


def resource_bootstrap(arguments):
    return any(row[0]=='bootstrap-resource' for routes in arguments.values() for row in routes)


def metadata_bootstrap(arguments):
    """Whole declarations permit a verified fallback to the common constructor."""
    return any(row[0] in ('--metadata-xml','--common-module-xml') for routes in arguments.values() for row in routes)


def ordinary_cf_inputs(data,frozen,arguments,expected,supplied):
    """Keep verified donor files out of the ordinary compilation context."""
    arguments_left={key:routes for key,routes in arguments.items() if key not in supplied}
    owners={data['entries'][key]['owner_id'] for key in arguments_left}
    if not owners:
        return arguments_left,owners,{}
    supplied_paths={name for key in supplied for name in data['entries'][key]['outputs']}
    supplied_paths.update(path for key in supplied for _,path,_ in arguments[key])
    files=partial_resource_files.resolve(data,frozen,expected)['files']
    targets={name:raw for name,raw in expected.items() if name not in supplied_paths and owners.intersection(files[name]['owner_ids'])}
    return arguments_left,owners,targets


def resource_records(data,frozen,names):
    """Infer bootstrap-only resource deltas independently of saved route labels."""
    owners={data['entries'][name]['owner_id'] for name in names if name in data['entries'] and name!=data['entries'][name]['owner_id']}
    records={}
    for oid in owners:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        path=definition['path'];node=partial.metadata_xml(frozen_bytes(frozen,path,data['files'][path]),oid)
        records[oid]=dict(id=oid,**definition,node=node)
    assets=native_streams.asset_owners(records);result=set()
    for name in names:
        rule=native_streams.bootstrap_route(assets,name)
        if rule is not None and rule['codec'] not in ('Module','ManagedForm','CommandInterface'):result.add(name)
    return result


def install_bootstrap_records(source,output,updates,service,entries,*,compiled_names=None):
    if updates.pop('root')!=service['root']:raise ValueError('Bootstrap compiler changed configuration root')
    compiled_versions=updates.pop('versions')
    updates['versions']=ibcmd_backend.updated_record_versions(service['versions'],compiled_versions,updates,
                                                             compiled_names=compiled_names)
    cf_records.replace_records(source,output,updates,expected_source=entries)


def install_supplied_streams(source,output,streams,supplied_versions,previous_versions,fingerprints,*,compiled=None,form_records=()):
    """Merge verified donor streams without replacing other native version entries."""
    versions=previous_versions
    if compiled is None:
        compiled=source
    else:
        compiled_entries,service=cf_records.record_fingerprints(compiled)
        versions=repository_cache.versions(service['versions'])
        if (compiled_entries.keys()!=fingerprints.keys()
                or any(compiled_entries[key]!=fingerprints[key] or versions.get(key)!=previous_versions[key]
                       for key in streams)):
            label='form ' if streams.keys()<=set(form_records) else ''
            raise ValueError(f'Ordinary compilation changed a supplied {label}record or version')
        fingerprints=compiled_entries
    versions=versions|{key:supplied_versions[key] for key in streams}
    updates=dict(streams,versions=repository_cache.version_bytes(versions))
    cf_records.replace_records(compiled,output,updates,expected_source=fingerprints,file_backed=True)


def compile_root_resources(compiler,source,output,platform,data,frozen,keys,expected,entries):
    import object_resources
    root=data['root_id']
    routes=partial_resource_files.root_resource_routes(data)
    files={name:raw for name,raw in expected.items() if any(object_resources.matches(routes[key],name) for key in keys)}
    service=cf_records.read_records(source,{'root','versions',root})
    directory=output.parent/'root-resources'
    codecs={routes[key]['codec'] for key in keys}
    with_dependencies=bool(codecs&{'HomePageWorkArea','CommandInterface'})
    bootstrap_context.write_root_resource_context(directory,data,frozen,service[root],platform,files,
                                                  with_dependencies=with_dependencies,
                                                  project_subsystems='CommandInterface' in codecs,source=source)
    candidate=output.parent/'root-resources.cf'
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    updates=cf_records.read_records(candidate,keys|{'root','versions'})
    install_bootstrap_records(source,output,updates,service,entries)


def bootstrap_inputs(data,frozen,selected,expected,source,platform):
    import value_name_projection

    selected=declaration_context_owners(data,selected)
    bodies=bootstrap_bodies(data,frozen,selected,expected)
    external_functions=bootstrap_context.plan_external_functions(data,frozen,bodies,expected,source)
    files,context=bootstrap_context.build_for_cf(data,frozen,bodies,expected,source,platform,owners=selected,
        preserve_children=bodies,external_functions=external_functions)
    if any(value_name_projection.provider_path(path) for path in expected):
        with cf_records.open_cf_records(source,file_backed=True) as read:
            files.update(value_name_projection.project_covered(
                data,data,frozen,files,files,lambda key:read(key)[1],platform))
    return bodies,files,context


def declaration_context_owners(data,selected):
    return {oid for oid in selected if oid==data['root_id'] or data['objects'][oid]['definition'] is not None}


def bootstrap_records(compiler,work,source,platform,names,data,selected,expected,frozen,entries,*,inputs=None):
    """Compile complete XML with stock bootstrap; return reviewed records.

    overlay/load do not create inline collections in ibcmd 0.4.1. Bootstrap
    owns application serialization. Unselected compressed source records and
    service headers survive without decoding or trusting bootstrap defaults.
    """
    directory=work/'inline-source'
    bodies,files,context=inputs if inputs is not None else bootstrap_inputs(data,frozen,selected,expected,source,platform)
    import external_function_compile
    import external_form_creation
    import projected_index_export
    import object_resources

    external_forms=external_form_creation.existing_layout_routes(data,files,names)
    if external_forms and not bodies and set(external_forms)==set(names):
        root=data['root_id']
        service=cf_records.read_records(source,{root,'root','versions'})
        updates,versions=external_form_creation.compile_context_layouts(
            compiler,data,service[root],platform,external_forms,files)
        updates.update(root=service['root'],versions=repository_cache.version_bytes(
            repository_cache.versions(service['versions'])|versions))
        return updates,service,context

    functions=external_function_compile.declarations(data,set(bodies)-context.get('external_source_functions',{}).keys(),expected)
    compiler_files=external_function_compile.prune(files,functions) if functions else files
    compiler_files=projected_index_export.compiler_files(data,selected,compiler_files)
    form_paths={path for path,raw in expected.items() if path.endswith('/Ext/Form.xml')
                and data['files'].get(path,{}).get('sha256')!=repository_cache.digest(raw)}
    import form_conditional_appearance

    bindings={path:key for key in names for path in data['entries'][key]['outputs'] if path in form_paths}
    compiler_files, appearance = form_conditional_appearance.prepare_workspace_edits(
        compiler,platform,data,frozen,compiler_files,bindings,lambda keys:cf_records.read_records(source,keys))
    ibcmd_backend.write_bootstrap_source(directory,compiler_files,form_paths=form_paths)
    candidate=work/'inline-built.cf'
    try:
        compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    except ibcmd_backend.CompilationRejected:
        import retained_form_attributes

        if not retained_form_attributes.bootstrap(compiler,work,candidate,platform=platform,data=data,frozen=frozen,
                files=compiler_files,paths=form_paths-{edit.path for edit in appearance.values()},bindings=bindings,
                read_original=lambda keys:cf_records.read_records(source,keys)):
            raise
    candidate_entries,_=cf_records.record_fingerprints(candidate)
    identities=set(selected)
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        name=definition['path']
        node=partial.metadata(directory/name,oid)
        identities.update(node.get('uuid') for node in node.iter() if node.get('uuid'))
    if any(name.split('.',1)[0] in identities for name in candidate_entries.keys()-entries.keys()):
        raise ValueError('Partial inline changes need new native stream inventory preparation')
    updates=cf_records.read_records(candidate,set(names)|{'root','versions'})
    if appearance:
        updates.update(form_conditional_appearance.finish_cf_edits(compiler,platform,appearance,updates))
    import calculation_link_retention

    resources=calculation_link_retention.workspace_routes(
        data,{data['entries'][key]['owner_id'] for key in names},expected)
    calculation_link_retention.restore_updates(updates,resources,entries,
        lambda keys:cf_records.read_records(source,keys),files=files,
        read_compiled=lambda keys:cf_records.read_records(candidate,keys))
    service=cf_records.read_records(source,{'root','versions'}|bodies)
    preserved={}
    for oid in sorted(bodies):
        children={key:row['class_id'] for key,row in data['objects'].items() if row['parent_id']==oid}
        updates[oid],preserved[oid]=native_collections.preserve(service[oid],updates[oid],oid,
            data['objects'][oid]['definition']['kind'],platform,children)
    restore_bootstrap_external_functions(updates,service,context.get('external_source_functions',{}))
    blocks=external_function_compile.compile_declarations(compiler,platform,data['root_id'],
        lambda key:cf_records.read_records(source,{key})[key],functions,lambda:object_resources.xml_records(files))
    for oid,block in blocks.items():
        updates[oid],_=native_collections.install_external_functions(updates[oid],oid,functions[oid]['members'],block)
    if bodies:context['native_collections']=preserved
    return updates,service,context


def restore_bootstrap_external_functions(updates, service, external_functions):
    for oid in updates.keys() & external_functions.keys():
        row=external_functions[oid]
        updates[oid],proof=native_collections.preserve_external_functions(service[oid],updates[oid],oid,row['members'])
        if proof!=native_collections.external_function_signature(row):
            raise ValueError('External data source functions changed during compilation')


def verify_overlay_external_functions(source, target, data, frozen, selected, changed, submitted):
    proofs=bootstrap_context.plan_external_functions(data,frozen,selected&changed,submitted,source,
        reference_owners=declaration_context_owners(data,selected))
    if not proofs:return
    bodies=cf_records.read_records(target,proofs)
    for oid,row in proofs.items():
        try:
            native_collections.verify_external_functions(bodies[oid],oid,row['members'],native_collections.external_function_signature(row))
        except ValueError as error:
            raise ValueError('Compiled partial owner differs from whole target file: '
                             +data['objects'][oid]['definition']['path']) from error


def compile_bootstrap(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries):
    updates,service,context=bootstrap_records(compiler,output.parent,source,platform,arguments,data,selected,expected,frozen,entries)
    install_bootstrap_records(source,output,updates,service,entries)
    return context


def complete_source_coverage(compiler,source,request,objects,frozen):
    report=compiler.export_configuration(source,frozen,request['platform'])
    root,rows,_=repository_cache._inventory(objects.items())
    state=dict(root_id=root,objects=rows,repository_id=request['repository_id'],
        repository_version=request['repository_version'],generation=None,cf_sha256=limits.file_digest(source))
    return partial.coverage(state,source,frozen,report)


def compile_complete_declarations(compiler,source,output,request,objects,edits,target_files):
    """Apply the partial constructor to declarations from a verified full CF."""
    frozen=compiler.work/'scoped-declaration-source'
    data=complete_source_coverage(compiler,source,request,objects,frozen)
    entries,_=cf_records.record_fingerprints(source)
    selected=set(edits)
    submitted={name:target_files[name] for _,name in edits.values()}
    for oid,(_,name) in edits.items():
        prior=partial.metadata(frozen/name,oid)
        node=xml_namespaces.parse(submitted[name].decode('utf-8-sig'))[0][0]
        inline_changes(prior,node)
    compile_bootstrap(compiler,source,output,request['platform'],edits,data,selected,submitted,frozen,entries)


def compile_complete_predefined_resources(compiler,source,output,request,objects,resources,target_files):
    """Compile selected predefined files with their verified plan context."""
    frozen=compiler.work/'scoped-predefined-source'
    data=complete_source_coverage(compiler,source,request,objects,frozen)
    entries,_=cf_records.record_fingerprints(source)
    selected={row['owner_id'] for row in resources.values()}
    submitted={row['path']:target_files[row['path']] for row in resources.values()}
    compile_bootstrap(compiler,source,output,request['platform'],resources,data,selected,submitted,frozen,entries)


def compile_records(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries,*,bootstrap=False):
    help_routes={key:route for key,route in partial_resource_files.opaque_help_routes(data,selected).items()
                 if key in arguments and all(row[0]=='bootstrap-opaque-help' for row in arguments[key])}
    modules={key:route for key,route in partial_form_files.opaque_routes(data,selected).items()
             if key in arguments and arguments[key][0][0] in (partial_form_files.OPAQUE_MODULE_OPTION,partial_form_files.OPAQUE_LAYOUT_OPTION)}
    if not (help_routes or modules):
        return compile_regular_records(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries,bootstrap=bootstrap)

    ordinary=arguments.keys()-help_routes.keys()-modules.keys()
    current=source
    context=None
    if ordinary:
        rows=partial_resource_files.resolve(data,frozen,expected)['files']
        owners=declaration_context_owners(data,selected)
        regular={name:raw for name,raw in expected.items() if set(rows[name]['owner_ids'])&owners}
        current=output.parent/'regular-records.cf'
        context=compile_regular_records(compiler,source,current,platform,{key:arguments[key] for key in ordinary},
            data,owners,regular,frozen,entries,bootstrap=bootstrap)
        entries,service=cf_records.record_fingerprints(current)
    else:
        service=cf_records.read_records(source,{'root','versions'})
    updates={}
    versions=service['versions']
    if modules:
        module_updates=partial_form_files.compile_opaque_forms(compiler,source,output.parent,platform,data,frozen,modules,expected)
        versions=ibcmd_backend.updated_record_versions(versions,module_updates.pop('versions'),module_updates)
        updates.update(module_updates)
    if help_routes:
        import opaque_help

        help_updates,compiled_names=opaque_help.compile_help(compiler,source,output.parent,platform,data,frozen,expected,help_routes)
        if help_updates.pop('root')!=service['root']:raise ValueError('Bootstrap compiler changed configuration root')
        versions=ibcmd_backend.updated_record_versions(versions,help_updates.pop('versions'),help_updates,compiled_names=compiled_names)
        updates.update(help_updates)
    updates['versions']=versions
    cf_records.replace_records(current,output,updates,expected_source=entries)
    return context


def compile_regular_records(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries,*,bootstrap=False):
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
    from form_standard_pictures import compiler_source

    staged=output.parent/'selected';staged.mkdir();args=[];modules=[]
    for key,routes in sorted(arguments.items()):
        for option,name,raw in routes:
            if option=='cf-load-form-module':modules.append((name,raw));continue
            if option=='--form-xml':
                raw=compiler_source(raw)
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
            if name in data['files']:previous[name]=frozen_bytes(frozen,name,data['files'][name])
            else:previous.pop(name,None)
        verify_export(report,directory,current,entries,data,selected,previous,set(arguments),platform=platform)
        for name,raw in modules:
            path=directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        compiler.load_indexed_tree(directory,output,current,platform,report.get('recovered_external_form_paths'))


def compile_xml(request,*,plan_only=False):
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked(), ExitStack() as scratch:
        basis,data=baseline.read_with_coverage(cache.directory)
        if basis.get('kind')!='partial' or basis['baseline_id']!=request['baseline_id']:
            raise ValueError('Active partial baseline changed')
        state,cf=cache.load_state(keyed=True)
        source_stamp=stamp(cf)
        if (state['generation'],state['cf_sha256'])!=(basis['cache_generation'],basis['cf_sha256']):
            raise ValueError('Partial baseline requires its original cache generation')
        folder=Path(basis['manifest_file']).parent;frozen=folder/'xml';working=baseline.editable_directory(basis)
        if (working/partial.MARKER).is_symlink() or (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():
            raise ValueError('Working directory belongs to another partial baseline')
        import partial_structure,root_registration_edits
        raw_snapshot=partial_resource_files.scan_inputs(data,frozen,working)
        scan_options=dict(source=cf,platform=basis['platform'])
        reader = partial_resource_files.DeclarationPass(data, frozen, working)
        ignored=partial_resource_files.empty_new_files(data,frozen,working,raw_snapshot,declaration_pass=reader,**scan_options)
        root_file=root_registration_edits.PLAN_FILE;root_edit=None
        if root_file in raw_snapshot:
            raw=frozen_bytes(working,root_file,raw_snapshot.pop(root_file))
            root_edit=root_registration_edits.read(data,cf,basis['platform'],raw)
        structure_snapshot={name:row for name,row in raw_snapshot.items() if name not in ignored}
        aliases=confirmed_search_aliases(data,frozen,working,structure_snapshot,cf,basis['platform'])
        external_resource_donor=bool(request.get('resource_cf'))
        structure=partial_structure.discover_with_retargets(data,frozen,working,structure_snapshot,
            root_edit=root_edit,source=cf,platform=basis['platform'],declaration_pass=reader,
            unchanged_declarations=aliases,external_resource_donor=external_resource_donor)
        del reader
        if structure is not None:
            import partial_structure_compilation
            if ignored:structure['ignored_empty_files']=sorted(ignored)
            state['objects']=dict(state['objects'])
            return partial_structure_compilation.run(request,basis,state,cf,data,frozen,working,structure_snapshot,structure,plan_only=plan_only)
        structure_snapshot.pop(partial_resource_files.ROOT_RESOURCE_PLAN,None)
        if 'object_ids' in request:
            wanted=request['object_ids']
            if not isinstance(wanted,list):raise ValueError('Select partial object_ids')
            snapshot,arguments,expected,changed_files,edits=sources(data,frozen,working,wanted,snapshot=structure_snapshot,aliases=aliases)
        else:
            wanted,snapshot=changed_owners(data,frozen,working,snapshot=structure_snapshot,aliases=aliases)
            arguments={};expected={};changed_files=[];edits={}
            if wanted:
                fresh=partial_resource_files.scan_working(data,frozen,working,**scan_options)
                checked,arguments,expected,changed_files,edits=sources(data,frozen,working,wanted,snapshot=fresh,aliases=aliases)
                if checked!=snapshot:raise ValueError('Partial files changed while selecting owners')
        import reference_name_projection

        selected_changes=set(changed_files)
        originals={name:raw for name,raw in expected.items() if reference_name_projection.resource(name)
                   or name in selected_changes and reference_name_projection.accepts(name)}
        projected=reference_name_projection.project_partial(data,data,frozen,cf,expected,originals,basis['platform'])
        unprojected={name:originals[name] for name in projected}
        if unprojected:
            expected.update(projected)
            arguments={key:[(option,path,projected.get(path,raw)) for option,path,raw in routes]
                       for key,routes in arguments.items()}
        form_cf=Path(request['form_cf']).resolve() if request.get('form_cf') else None
        supplied_forms=partial_form_files.supplied_form_records(arguments) if form_cf else set()
        if form_cf and arguments and not supplied_forms:
            raise ValueError('form_cf requires existing managed-form edits')
        import calculation_link_retention
        import external_native_donor
        import projected_index_export

        resource_cf=Path(request['resource_cf']).resolve() if request.get('resource_cf') else None
        supplied_resources={}
        supplied_bodies={}
        index_routes=projected_index_export.workspace_routes(data,wanted,changed_files)
        supplied_indexes=index_routes if resource_cf is not None else {}
        compiled_indexes=index_routes if resource_cf is None else {}
        resource_stamp=None
        if resource_cf is not None:
            supplied_resources=calculation_link_retention.workspace_routes(data,wanted,changed_files)
            supplied_bodies=external_native_donor.workspace_bodies(data,wanted,changed_files)
        resource_keys=supplied_resources.keys()|supplied_indexes.keys()
        if resource_cf is not None:
            supplied_keys=resource_keys|supplied_bodies.keys()
            if not supplied_keys or not supplied_keys<=arguments.keys():
                raise ValueError('resource_cf needs changed calculation data, additional indexes or external table declarations')
            resource_stamp=stamp(resource_cf)
        supplied=supplied_forms|resource_keys|compiled_indexes.keys()|supplied_bodies.keys()
        ordinary,owners,ordinary_expected=arguments,set(wanted),expected
        if supplied:
            ordinary,owners,ordinary_expected=ordinary_cf_inputs(data,frozen,arguments,expected,supplied)
        resources=resource_bootstrap(ordinary);metadata=metadata_bootstrap(ordinary)
        import owner_presentation_changes

        presentation_edits={}
        if not supplied and ordinary and set(ordinary)<=owners and all(
                len(routes)==1 and routes[0][0]=='--metadata-xml' for routes in ordinary.values()):
            presentation_edits=owner_presentation_changes.workspace_plan(data,frozen,ordinary,ordinary_expected)
            if presentation_edits:
                bodies=cf_records.read_records(cf,presentation_edits)
                if not all(owner_presentation_changes.supported(bodies[oid],edit) for oid,edit in presentation_edits.items()):
                    presentation_edits={}
        options_used={row[0] for routes in ordinary.values() for row in routes}
        compiler_name=(owner_presentation_changes.COMPILER if presentation_edits else
            'ibcmd-information-indexes' if compiled_indexes and not ordinary else
            'verified-external-body-cf' if supplied_bodies and not ordinary else
            'verified-resource-cf' if resource_keys and not ordinary else
            'verified-form-cf' if supplied_forms and not ordinary else 'ibcmd-bootstrap-resources' if resources else
            'ibcmd-bootstrap-root-resources' if 'bootstrap-root-resource' in options_used else
            'ibcmd-bootstrap-opaque-help' if options_used=={'bootstrap-opaque-help'} else
            'ibcmd-opaque-form-layout' if partial_form_files.OPAQUE_LAYOUT_OPTION in options_used else
            'ibcmd-indexed-opaque-form-module' if partial_form_files.OPAQUE_MODULE_OPTION in options_used else
            'ibcmd-overlay+form-modules' if 'cf-load-form-module' in options_used else 'ibcmd-overlay')
        result=dict(schema=1,kind='partial-compilation-plan' if plan_only else 'partial-compilation',compilation_only=True,baseline_id=basis['baseline_id'],repository_id=basis['repository_id'],
                    repository_version=basis['repository_version'],source_cf_sha256=basis['cf_sha256'],
                    cache_generation=state['generation'],platform=basis['platform'],compiler=compiler_name,object_ids=sorted(wanted),
                    changed_files=changed_files,deleted_files=sorted(set(changed_files)-expected.keys()),captured=False,committed=False,has_changes=bool(arguments))
        if unprojected:result['projected_reference_files']=projection_proofs(unprojected)
        if supplied_forms:result['supplied_form_records']=sorted(supplied_forms)
        if resource_keys:result['supplied_resource_records']=sorted(resource_keys)
        result.update(external_native_donor.body_report(supplied_bodies))
        if compiled_indexes:result['compiled_information_index_records']=sorted(compiled_indexes)
        if ignored:result['ignored_empty_files']=sorted(ignored)
        missing_modules=partial_form_files.unmaterialized_modules(data,snapshot)
        if missing_modules:result['unmaterialized_form_modules']=missing_modules
        result['source_objects']={oid:state['objects'][oid] for oid in sorted(wanted)}
        for oid,change in edits.items():
            if any(key.split('.',1)[0] in change['removed'] for key in state['objects'][oid]['externals']):
                raise ValueError('Partial inline deletion needs native stream topology preparation')
        if edits:result['inline_changes']=edits
        ordinary_edits=edits.keys()-supplied_bodies.keys()
        if ordinary_edits and not resources:result['compiler']='ibcmd-bootstrap-inline'
        state_path=cf.parent/'repository-state.json'
        result['source_state_sha256']=limits.file_digest(state_path)
        if plan_only:
            required=set(wanted)
            if data['objects'][data['root_id']]['definition'] is not None and resources:
                import partial_home_page

                required.update(partial_home_page.native_forms(data,cf,basis['platform'],expected.get(partial_home_page.PATH)))
            for oid in wanted:
                definition=data['objects'][oid]['definition']
                if definition is not None and definition['kind'].endswith('Form'):required.add(data['objects'][oid]['parent_id'])
            result.update(snapshot_ids=sorted(required),external_snapshot_ids=sorted({data['entries'][key]['owner_id'] for key in arguments if key!=data['entries'][key]['owner_id']}),
                          routed_records=[dict(name=key,owner_id=data['entries'][key]['owner_id'],
                                              option='ibcmd-information-indexes' if key in compiled_indexes else
                                                     'verified-resource-cf' if key in resource_keys or key in supplied_bodies else row[0],path=row[1])
                                          for key,routes in sorted(arguments.items()) for row in routes])
        if plan_only or not arguments:
            if partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot:raise ValueError('Partial working files changed during planning')
            return result
        destination=compilation_destination(request['output_directory'],cache.directory,working)
        full_source=cf
        if (request.get('minimal_cf') and not (supplied or ordinary_edits or resources or presentation_edits)
                and partial_cf.eligible(data,owners,ordinary)):
            folder_cf=Path(scratch.enter_context(TemporaryDirectory(prefix='crs-fragment-')))
            cf=folder_cf/'base.cf'
            result['fragment_records']=partial_cf.build(full_source,cf,data,state,owners,ordinary)
            before,service=cf_records.record_fingerprints(cf)
        else:
            before,service=source_inventory(cf,data)
        old_versions=repository_cache.versions(service['versions'])
        donor_streams={};donor_versions={}
        if supplied_forms:
            routes=partial_form_files.supplied_form_routes(data,{key:arguments[key] for key in supplied_forms},expected)
            donor_streams,form_versions=partial_form_files.read_supplied_form_streams(
                cf,form_cf,data,frozen,routes,expected,before)
            donor_versions.update(form_versions)
        if supplied_resources:
            streams,versions=calculation_link_retention.read_supplied_resources(
                resource_cf,data['root_id'],supplied_resources,lambda keys:cf_records.read_records(cf,keys,expected_names=before))
            donor_streams.update(streams)
            donor_versions.update(versions)
        if supplied_indexes:
            streams,versions=projected_index_export.read_donor(
                resource_cf,data['root_id'],basis['platform'],supplied_indexes,expected)
            donor_streams.update(streams)
            donor_versions.update(versions)
        if supplied_bodies:
            bodies,versions=external_native_donor.read(resource_cf,data['root_id'],basis['platform'],set(supplied_bodies),
                state['objects'],lambda keys:cf_records.read_records(cf,keys,expected_names=before))
            donor_streams.update(bodies)
            donor_versions.update(versions)
        options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
        root_routes=partial_resource_files.root_resource_routes(data)
        commands={key:root_routes[key]['path'] for key,routes in ordinary.items()
                  if key in root_routes and any(row[0]=='--command-interface' for row in routes)}
        forms={key:path for key,routes in ordinary.items() for option,path,_ in routes if option=='--form-xml'}
        supplied_paths={path for key in supplied for _,path,_ in arguments[key]}
        modules={key:(path,path) for key,routes in ordinary.items() for option,path,_ in routes
                 if path in data['files'] and (option=='--module' or key in root_routes
                     and root_routes[key]['codec']=='Module' and path==root_routes[key]['path'])}
        original_modules=cf_records.read_records(cf,modules,expected_names=before) if modules else {}
        module_baseline={path:frozen_bytes(frozen,path,data['files'][path]) for path,_ in modules.values()}
        with ibcmd_backend.Compiler(options) as compiler:
            first_error=None;retry=None
            for attempt in range(2):
                attempt_dir=compiler.work/('retry' if attempt else 'initial');attempt_dir.mkdir()
                output=attempt_dir/'compiled.cf'
                routed=ordinary
                if retry=='root command interface':
                    routed={key:[('bootstrap-root-resource',path,raw) for _,path,raw in routes] if key in commands else routes
                            for key,routes in ordinary.items()}
                try:
                    context=None
                    regular_cf=None
                    if routed:
                        regular_cf=attempt_dir/'ordinary.cf' if supplied else output
                        if presentation_edits and not attempt:
                            owner_presentation_changes.compile_cf(compiler,data,basis['platform'],cf,regular_cf,before,presentation_edits)
                        else:
                            context=compile_records(compiler,cf,regular_cf,basis['platform'],routed,data,owners,ordinary_expected,frozen,before,
                                                    bootstrap=bool(ordinary_edits) or resources or retry in ('metadata','form'))
                    if supplied:
                        streams,versions=donor_streams,donor_versions
                        if compiled_indexes:
                            import projected_index_compile

                            compiled_streams,compiled_versions=projected_index_compile.compile_streams(
                                compiler,basis['platform'],data['root_id'],
                                lambda keys:cf_records.read_records(regular_cf or cf,keys),compiled_indexes,expected)
                            streams=streams|compiled_streams
                            versions=versions|compiled_versions
                        install_supplied_streams(
                            cf,output,streams,versions,old_versions,before,compiled=regular_cf,form_records=supplied_forms)
                    root=data['root_id']
                    if root in routed and 'Configuration.xml' in changed_files:
                        import root_prefix_projection

                        source_root=cf_records.read_records(cf,{root})[root]
                        body=cf_records.read_records(output,{root})[root]
                        try:
                            restored=root_prefix_projection.restore_xml_body(source_root,body,root,
                                basis['platform'],expected['Configuration.xml'])
                        except ValueError as error:
                            raise ibcmd_backend.ExportMismatch(str(error)) from error
                        if restored!=body:
                            repaired=attempt_dir/'root-prefix.cf'
                            cf_records.replace_records(output,repaired,{root:restored},file_backed=True)
                            repaired.replace(output)
                    after,new_service=cf_records.record_fingerprints(output)
                    if set(after)!=set(before):raise ValueError('Compiler changed partial CF record inventory')
                    if modules and compiler.restore_compiled_module_info(output,original_modules,modules,module_baseline,
                            expected,basis['platform'],known_members=after.keys(),allow_default_wrapper=False):
                        after,new_service=cf_records.record_fingerprints(output)
                    output_stamp=stamp(output)
                    changed={name for name in before if before[name]!=after[name]}
                    if changed-set(arguments)-{'versions'}:raise ValueError('Compiler changed unselected native CF records')
                    if context is None:
                        verify_overlay_external_functions(cf,output,data,frozen,set(wanted),changed,expected)
                    new_versions=repository_cache.versions(new_service['versions'])
                    partial_cf.verify_versions(old_versions,new_versions,arguments.keys())
                    exported=attempt_dir/'exported'
                    report=compiler_export(compiler,output,exported,basis['platform'])
                    verified_types={}
                    omitted=verify_export(report,exported,output,after,data,set(wanted),expected,set(arguments),
                                          platform=basis['platform'],verified_types=verified_types)
                    if verified_types:result['verified_return_types']=verified_types
                except ValueError as error:
                    mismatch='Compiled partial owner differs from whole target file: '
                    reason=str(error)
                    if (not attempt and not ordinary_edits and not resources and ordinary
                            and reason.removeprefix(mismatch) not in supplied_paths):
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
                        elif metadata and (isinstance(error,(ibcmd_backend.CompilationRejected,ibcmd_backend.ExportMismatch))
                                           or reason.startswith(mismatch)):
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
            if partial_resource_files.scan_working(data,frozen,working,**scan_options)!=snapshot or repository_cache.cf_digest(full_source)!=basis['cf_sha256']:
                raise ValueError('Partial source or working files changed during compilation')
            if stamp(full_source)!=source_stamp or stamp(output)!=output_stamp:raise ValueError('Partial CF changed during compilation')
            if resource_cf is not None and stamp(resource_cf)!=resource_stamp:
                raise ValueError('resource_cf changed during partial compilation')
            # Changed inputs are verified on the exact buffer used to build the diff.
            diff_paths=set(changed_files) if changed-{'versions'} else set()
            for name in expected:
                if name in diff_paths or name not in data['files']:continue
                frozen_file(frozen,name,data['files'][name])
            partial.verify(folder,basis)
            if (working/partial.MARKER).read_bytes()!=(frozen/partial.MARKER).read_bytes():raise ValueError('Partial working marker changed')
            result.update(has_changes=bool(changed-{'versions'}),changed_records=sorted(changed-{'versions'}),
                          preserved_records=len(before)-len(changed),compiled_cf_sha256=limits.file_digest(output))
            if not result['has_changes']:return result
            def original_bytes(name):
                if name not in data['files']:return b''
                try:return frozen_bytes(frozen,name,data['files'][name])
                except ValueError as exc:raise ValueError('Frozen partial source changed') from exc
            difference=''.join(object_changes.file_diff(original_bytes(name),expected.get(name,b''),name)
                               for name in changed_files)
            return publish(result,output,expected,partial_resource_files.resolve(data,frozen,expected)['files'],
                           difference,destination,unprojected=unprojected)
