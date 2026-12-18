"""Select, compile and verify native records for complete and partial CF builds."""

from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file, relative as relative_path
from pathlib import Path
import shutil
import uuid

from crs_tools.formats import cf_records
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.repository import cf_versions
from crs_tools.repository.cf_versions import updated_record_versions
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.exports.export_files import export_paths
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.exports import partial_vendor_support
from crs_tools.changes import partial_cf
from crs_tools.changes.compiled_metadata import inline_changes
from crs_tools.exports import partial_baseline as partial
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.changes import partial_form_files
from crs_tools.changes import partial_resource_files
from crs_tools.changes.opaque_help import opaque_help_routes
from crs_tools.changes.native_owner_paths import opaque_root_routes
from crs_tools.exports.configuration_inventory import projection_proofs
from crs_tools.changes import bootstrap_context
from crs_tools.changes import calculation_register_search
from crs_tools.metadata import native_collections, native_external_functions
from crs_tools.exports import export_coverage
from crs_tools.formats import commit_json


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


def unprojected_files(directory,review):
    from crs_tools.changes import reference_name_projection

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
    result.update(diff_sha256=cf_versions.digest(diff_bytes),compiled_cf_sha256=limits.file_digest(output))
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
        result['submitted_files']={name:dict(bytes=len(raw),sha256=cf_versions.digest(raw),owner_ids=file_rows[name]['owner_ids'])
                                   for name,raw in expected.items()}
        from crs_tools.exports.export_snapshot import write_files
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
    help_routes=opaque_help_routes(data,selected)
    module_routes=partial_form_files.opaque_routes(data,selected)
    opaque_owners={route['owner_id'] for route in (*help_routes.values(),*module_routes.values())}
    if any(data['objects'][oid]['definition'] is None and oid!=data['root_id'] and oid not in opaque_owners for oid in selected):
        raise ValueError('Partial XML compilation requires a source metadata definition')
    if snapshot is None:snapshot=partial_resource_files.scan_working(data,frozen,working)
    snapshot=partial_vendor_support.editable_snapshot(data,snapshot,working,frozen=frozen)
    aliases=aliases or {}
    originals=originals or {}
    opaque_routes=opaque_root_routes(data)|help_routes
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
    owners=native_asset_owners.asset_owners(records)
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
            if cf_versions.digest(target)!=snapshot[name]['sha256']:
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
                option=partial_resource_files.opaque_resource_option(opaque_routes,key,name)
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
    physical={path.relative_to(directory).as_posix() for path in export_paths(directory)}-{'.ibcmd/index.tsv'}
    if report.get('export',{}).get('files_written')!=len(physical):raise ValueError('Partial compiler physical file inventory differs from report')
    def read_output(name):
        path=directory/name
        if path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Oversized partial compiler output')
        return path.read_bytes()
    expanded=export_coverage.companion_outputs({key:row['outputs'] for key,row in found.items() if row['disposition']=='supported'},physical,read_output)
    for key,paths in expanded.items():
        found[key]['outputs']=paths
        if selected_output(key):actual.update(paths)
    if help_routes is None:help_routes=opaque_help_routes(data,selected)
    if help_routes:
        from crs_tools.changes import object_resources
        for key in routed & help_routes.keys():
            bundle={name for name in expected if object_resources.matches(help_routes[key],name)}
            if set(found[key]['outputs'])!=bundle:
                raise ValueError('Compiled Help output differs from the selected bundle: '+key)
    omitted=partial_form_files.omitted_modules(output,data,expected,actual)
    if cleared:omitted.update(partial_resource_files.omitted_resources(entries,expected,actual,cleared))
    empty_proofs={}
    if root_routes is None and data.get('root_id') in selected:
        root_routes=opaque_root_routes(data)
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
            from crs_tools.changes import external_form_types

            stream, = [key for key,row in found.items() if key.endswith('.0') and name in row['outputs']]
            root=data['root_id']
            providers=partial_cf.xml_providers(data,[target])
            image=cf_records.read_records(output,{'root',root,stream} | (providers & entries.keys()))
            cf_records.require_root(image['root'],root)
            restored=external_form_types.recover_addressed(raw,image[stream],image,root,platform)
            equal=xml_compare.file_equal(name,target,restored)
        if not equal and name in functions:
            from crs_tools.changes import external_function_types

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
        if cf_versions.digest(target)!=current['sha256']:raise ValueError('Partial files changed while selecting owners')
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


def compiler_export(compiler,source,directory,platform,*,indexed=False):
    """An opaque/failed unselected entry does not erase the checked report."""
    # The intermediate cf load must receive exactly the compiler's indexed tree.
    return compiler.export_configuration(source,directory,platform,allow_partial=True,indexed=indexed,
                                         recover_configuration_assets=not indexed)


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
    assets=native_asset_owners.asset_owners(records);result=set()
    for name in names:
        rule=native_streams.bootstrap_route(assets,name)
        if rule is not None and rule['codec'] not in ('Module','ManagedForm','CommandInterface'):result.add(name)
    return result


def install_bootstrap_records(source,output,updates,service,entries,*,compiled_names=None):
    if updates.pop('root')!=service['root']:raise ValueError('Bootstrap compiler changed configuration root')
    compiled_versions=updates.pop('versions')
    updates['versions']=updated_record_versions(service['versions'],compiled_versions,updates,
                                                             compiled_names=compiled_names)
    cf_records.replace_records(source,output,updates,expected_source=entries)


def install_supplied_streams(source,output,streams,supplied_versions,previous_versions,fingerprints,*,compiled=None,form_records=()):
    """Merge verified donor streams without replacing other native version entries."""
    versions=previous_versions
    if compiled is None:
        compiled=source
    else:
        compiled_entries,service=cf_records.record_fingerprints(compiled)
        versions=cf_versions.versions(service['versions'])
        if (compiled_entries.keys()!=fingerprints.keys()
                or any(compiled_entries[key]!=fingerprints[key] or versions.get(key)!=previous_versions[key]
                       for key in streams)):
            label='form ' if streams.keys()<=set(form_records) else ''
            raise ValueError(f'Ordinary compilation changed a supplied {label}record or version')
        fingerprints=compiled_entries
    versions=versions|{key:supplied_versions[key] for key in streams}
    updates=dict(streams,versions=cf_versions.version_bytes(versions))
    cf_records.replace_records(compiled,output,updates,expected_source=fingerprints,file_backed=True)


def compile_root_resources(compiler,source,output,platform,data,frozen,keys,expected,entries):
    from crs_tools.changes import object_resources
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
    from crs_tools.changes import value_name_projection

    selected=declaration_context_owners(data,selected)
    bodies=bootstrap_context.bootstrap_bodies(data,frozen,selected,expected)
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
    from crs_tools.changes import external_function_compile
    from crs_tools.changes import external_form_creation
    from crs_tools.exports import projected_index_export
    from crs_tools.changes import object_resources

    external_forms=external_form_creation.existing_layout_routes(data,files,names)
    if external_forms and not bodies and set(external_forms)==set(names):
        root=data['root_id']
        service=cf_records.read_records(source,{root,'root','versions'})
        updates,versions=external_form_creation.compile_context_layouts(
            compiler,data,service[root],platform,external_forms,files)
        updates.update(root=service['root'],versions=cf_versions.version_bytes(
            cf_versions.versions(service['versions'])|versions))
        return updates,service,context

    functions=external_function_compile.declarations(data,set(bodies)-context.get('external_source_functions',{}).keys(),expected)
    compiler_files=external_function_compile.prune(files,functions) if functions else files
    compiler_files=projected_index_export.compiler_files(data,selected,compiler_files)
    form_paths={path for path,raw in expected.items() if path.endswith('/Ext/Form.xml')
                and data['files'].get(path,{}).get('sha256')!=cf_versions.digest(raw)}
    from crs_tools.changes import form_appearance_edits

    bindings={path:key for key in names for path in data['entries'][key]['outputs'] if path in form_paths}
    compiler_files, appearance = form_appearance_edits.prepare_workspace_edits(
        compiler,platform,data,frozen,compiler_files,bindings,lambda keys:cf_records.read_records(source,keys))
    write_bootstrap_source(directory,compiler_files,form_paths=form_paths)
    candidate=work/'inline-built.cf'
    try:
        compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    except CompilationRejected:
        from crs_tools.changes import retained_form_attributes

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
        updates.update(form_appearance_edits.finish_cf_edits(compiler,platform,appearance,updates))
    from crs_tools.changes import calculation_link_retention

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
        updates[oid],_=native_external_functions.install_external_functions(updates[oid],oid,functions[oid]['members'],block)
    if bodies:context['native_collections']=preserved
    return updates,service,context


def restore_bootstrap_external_functions(updates, service, external_functions):
    for oid in updates.keys() & external_functions.keys():
        row=external_functions[oid]
        updates[oid],proof=native_external_functions.preserve_external_functions(service[oid],updates[oid],oid,row['members'])
        if proof!=native_external_functions.external_function_signature(row):
            raise ValueError('External data source functions changed during compilation')


def verify_overlay_external_functions(source, target, data, frozen, selected, changed, submitted):
    proofs=bootstrap_context.plan_external_functions(data,frozen,selected&changed,submitted,source,
        reference_owners=declaration_context_owners(data,selected))
    if not proofs:return
    bodies=cf_records.read_records(target,proofs)
    for oid,row in proofs.items():
        try:
            native_external_functions.verify_external_functions(bodies[oid],oid,row['members'],native_external_functions.external_function_signature(row))
        except ValueError as error:
            raise ValueError('Compiled partial owner differs from whole target file: '
                             +data['objects'][oid]['definition']['path']) from error


def compile_bootstrap(compiler,source,output,platform,arguments,data,selected,expected,frozen,entries):
    updates,service,context=bootstrap_records(compiler,output.parent,source,platform,arguments,data,selected,expected,frozen,entries)
    install_bootstrap_records(source,output,updates,service,entries)
    return context


def complete_source_coverage(compiler,source,request,objects,frozen):
    report=compiler.export_configuration(source,frozen,request['platform'])
    from crs_tools.cache import repository_cache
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
    help_routes={key:route for key,route in opaque_help_routes(data,selected).items()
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
        versions=updated_record_versions(versions,module_updates.pop('versions'),module_updates)
        updates.update(module_updates)
    if help_routes:
        from crs_tools.changes import opaque_help

        help_updates,compiled_names=opaque_help.compile_help(compiler,source,output.parent,platform,data,frozen,expected,help_routes)
        if help_updates.pop('root')!=service['root']:raise ValueError('Bootstrap compiler changed configuration root')
        versions=updated_record_versions(versions,help_updates.pop('versions'),help_updates,compiled_names=compiled_names)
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
    from crs_tools.compiler.form_standard_pictures import compiler_source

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
