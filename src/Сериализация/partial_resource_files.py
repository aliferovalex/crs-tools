"""Whole compound resources in a sparse basis; no application serialization.

An existing primary Help/Picture/XML-template file authorizes replacing its
companions. Other sparse omissions, notably form modules, remain incomplete.
The compiler's complete inverse export must prove every proposed binding.
"""
import copy
from pathlib import PurePosixPath
import re
import uuid

import native_streams
import object_resources
import partial_baseline as partial
import partial_form_files
import partial_vendor_support
import resource_limits as limits
from xml.etree import ElementTree as ET


ROOT_RESOURCE_PLAN='Configuration.Resources.json'
ROOT_OPTIONS={'Module':'--module','CommandInterface':'--command-interface',
              'Help':'bootstrap-root-resource','Picture':'bootstrap-root-resource',
              'ClientApplicationInterface':'bootstrap-root-resource','HomePageWorkArea':'bootstrap-root-resource',
              'StandaloneContent':'bootstrap-root-resource'}


def root_resource_inputs(paths):
    """Recognize an addressable submission of whole, canonical root bundles."""
    routes={suffix:route for suffix,route in native_streams.routes('Configuration').items()
            if route['codec'] in ROOT_OPTIONS}
    groups={}
    for name in paths:
        if name==ROOT_RESOURCE_PLAN:continue
        matches=[suffix for suffix,route in routes.items() if object_resources.matches(route,name)]
        if len(matches)!=1:return {}
        groups.setdefault(matches[0],set()).add(name)
    if any(routes[suffix]['path'] not in names for suffix,names in groups.items()):return {}
    return {suffix:dict(routes[suffix],files=names) for suffix,names in groups.items()}


def declarations(data,frozen,working,paths):
    from partial_compilation import frozen_file
    import xml_compare
    definitions={row['definition']['path']:oid for oid,row in data['objects'].items() if row.get('definition')}
    records={};targets={};candidates={}
    for name in paths:
        if name not in definitions and (name in data['files'] or not name.endswith('.xml')):continue
        raw=frozen_file(working,name,paths[name]).read_bytes()
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe partial resource owner XML')
        top=ET.fromstring(raw)
        if top.tag!=partial.export.Q+'MetaDataObject':
            if name in definitions:raise ValueError('Invalid partial resource owner declaration')
            continue
        if len(top)!=1:raise ValueError('Invalid partial resource owner declaration')
        after=top[0];oid=after.get('uuid');row=data['objects'].get(oid)
        if not row or not row.get('definition'):continue
        definition=row['definition'];old=definition['path'];source=frozen_file(frozen,old,data['files'][old])
        before=partial.metadata(source,oid)
        if before.tag!=after.tag:raise ValueError('Partial resource owner cannot change class')
        records[oid]=dict(id=oid,**definition,node=before)
        changed=name!=old or not xml_compare.file_equal(name,source.read_bytes(),raw)
        candidates.setdefault(oid,[]).append((changed,dict(definition,id=oid,path=name,node=after)))
    for oid,rows in candidates.items():
        changed=[row for active,row in rows if active]
        if len(changed)>1:raise ValueError('Duplicate partial metadata UUID')
        targets[oid]=changed[0] if changed else rows[0][1]
    return records,targets


def empty_new_files(data,frozen,working,paths):
    """A new empty optional file without a native row changes no configuration."""
    names=set(paths)-data['files'].keys()
    if not names:return set()
    from partial_compilation import frozen_file
    records,targets=declarations(data,frozen,working,paths)
    resources=object_resources.plan_records(records,targets,paths);assets=native_streams.asset_owners(targets);ignored=set()
    candidates,occupied=root_resource_candidates(data,paths)
    for suffix,route in candidates.items():
        name=route['path']
        if suffix in occupied or route['codec'] not in ('Module','Help'):continue
        if route['codec']=='Module' and paths[name]['bytes'] not in (0,3):continue
        if object_resources.empty_file(route,frozen_file(working,name,paths[name]).read_bytes()):
            if any(path!=name and object_resources.matches(route,path) for path in paths):
                raise ValueError('Empty resource has supplied companion files: '+name)
            ignored.add(name)
    for key in resources['whole']-data['entries'].keys():
        route=resources['routes'][key];name=route['path']
        if name not in names or native_streams.bootstrap_route(assets,key) is None:continue
        if route['codec'] not in ('Module','Help','Predefined','AdditionalIndexes','Aggregates','CommandInterface','Template'):continue
        raw=frozen_file(working,name,paths[name]).read_bytes()
        if object_resources.empty_file(route,raw):
            companions={path for path in paths if path!=name and object_resources.matches(route,path)}
            if companions:raise ValueError('Empty resource has supplied companion files: '+name)
            ignored.add(name)
    return ignored


def scan_inputs(data,frozen,working):
    protected={name:data['files'][name] for name in data.get('vendor_support',{})}
    return partial_vendor_support.editable_snapshot(data,partial.scan(working,vendor_files=protected),working,frozen=frozen)


def scan_working(data,frozen,working,*,include_root_plan=False):
    from root_registration_edits import PLAN_FILE
    paths=scan_inputs(data,frozen,working);ignored=empty_new_files(data,frozen,working,paths)
    ignored.add(PLAN_FILE)
    if not include_root_plan:ignored.add(ROOT_RESOURCE_PLAN)
    return {name:row for name,row in paths.items() if name not in ignored}


def retargeted_owners(data,frozen,working,paths,structure,source,platform):
    """Select materialized owners whose readable metadata/resource links change UUID."""
    from partial_compilation import frozen_file
    import ibcmd_backend,xml_compare
    records,targets=declarations(data,frozen,working,paths)
    removed=set(structure['plan']['removed_ids']) if structure else set()
    opaque=set(structure['plan'].get('opaque_root_removal_ids',())) if structure else set()
    removed_streams=structure['plan'].get('resource_lifecycle',{}).get('removed_streams',{}) if structure else {}
    if structure:targets.update(structure['records'])
    missing=removed-records.keys()-opaque
    files={data['objects'][oid]['definition']['path']:frozen_file(frozen,
        data['objects'][oid]['definition']['path'],data['files'][data['objects'][oid]['definition']['path']]).read_bytes() for oid in missing}
    records.update(object_resources.xml_records(files))
    resources=object_resources.plan_records(records,targets,paths,entries=data['entries'])
    def read(names):
        if source is None:raise ValueError('Resource reference selection requires the original CF')
        return ibcmd_backend.read_records(source,names)
    retired_ids=set(removed)
    if opaque:
        from opaque_root_removals import prove
        retired_ids.update(value for row in prove(data,read(opaque),opaque,platform).values() for value in row['generated'])
    whole={key for key in resources['whole'] if data['entries'].get(key,{}).get('owner_id') not in removed}
    streams=object_resources.retargeted(records,targets,data['entries'],whole,read,retired_ids)
    unchanged=set()
    retired=object_resources.retired_identities(records,targets,retired_ids)
    if retired:
        for oid in records.keys()&targets.keys()-removed:
            before=records[oid]['path'];after=targets[oid]['path']
            if before==after and xml_compare.file_equal(after,
                    frozen_file(frozen,before,data['files'][before]).read_bytes(),frozen_file(working,after,paths[after]).read_bytes()):
                unchanged.add(oid)
    bodies=object_resources.retargeted_metadata(records,targets,unchanged,read,retired_ids)
    import predefined_rebinding
    value_files={}
    for key in resources['whole'] & data['entries'].keys():
        route=resources['routes'][key];name=route['path']
        if route['codec']!='Predefined':continue
        raw=frozen_file(working,name,paths[name]).read_bytes()
        if name in data['files'] and xml_compare.file_equal(name,frozen_file(frozen,name,data['files'][name]).read_bytes(),raw):continue
        value_files[name]=raw
    if value_files:
        for key in resources['whole'] & data['entries'].keys():
            route=resources['routes'][key];name=route['path']
            if name.endswith('.xml') and route['codec'] not in ('Predefined','Help','Picture'):
                value_files[name]=frozen_file(working,name,paths[name]).read_bytes()
    values=predefined_rebinding.proof(records,targets,data['entries'],value_files,records.keys()-removed,read)
    root_retargets={}
    if retired and structure:
        routes=opaque_root_routes(data)
        candidates={key for key,route in routes.items() if key not in removed_streams and route['path'] in paths
                    and route['codec'] in native_streams.STRUCTURED_CODECS}
        if candidates:
            root_retargets={key:sorted(refs&retired) for key,refs in opaque_root_references(data,read,candidates,platform).items() if refs&retired}
    owners=({data['entries'][key]['owner_id'] for key in streams}|bodies.keys()
        |values.get('bodies',{}).keys()|{data['entries'][key]['owner_id'] for key in values.get('streams',{})}
        |{row['owner_id'] for row in values.get('changes',{}).values()})
    return owners,root_retargets


def root_resource_candidates(data,paths):
    """Find canonical new files and reserve even unexported root slots."""
    root=data['objects'].get(data.get('root_id'))
    if root is None or root['definition'] is not None:return {},set()
    candidates={suffix:route for suffix,route in native_streams.routes('Configuration').items()
                if route['codec'] in ROOT_OPTIONS and route['path'] in paths and route['path'] not in data['files']}
    if not candidates:return {},set()
    known={name.casefold() for name in data['files']}
    candidates={suffix:route for suffix,route in candidates.items() if route['path'].casefold() not in known}
    occupied={'.'+key.partition('.')[2] for key in root['entries']}
    return candidates,occupied


def new_root_resource_routes(data,paths,source,platform):
    """Use the actual configuration feature UUID for new compiler-owned streams."""
    import ibcmd_backend,native_configuration_reader as reader,native_metadata

    candidates,occupied=root_resource_candidates(data,paths)
    if not candidates:return {}
    if candidates.keys()&occupied:
        names=[candidates[suffix]['path'] for suffix in sorted(candidates.keys()&occupied)]
        raise ValueError('Canonical root resource slot already has a native stream: '+', '.join(names))
    if source is None:raise ValueError('New root resource requires its source CF')
    root=data['root_id'];raw=ibcmd_backend.read_records(source,{root})[root]
    docs=native_metadata.Parser(raw.decode('utf-8-sig')).documents()
    feature=reader.contained_objects(docs,root,platform)[reader.ROOT_FEATURE_CLASS]
    routes={}
    for suffix,route in candidates.items():
        name=route['path'];key=feature+suffix
        if key in data['entries']:raise ValueError('New root resource key is already in the CF inventory: '+key)
        codec=route['codec']
        if codec=='Module' and paths[name]['bytes']>limits.get('module_bytes'):
            raise ValueError('Partial module exceeds module_bytes')
        routes[key]=dict(kind='Configuration',owner_id=root,codec=codec,path=name,option=ROOT_OPTIONS[codec])
    return routes


def root_resource_requests(paths,working):
    """Read the versioned removal document before resolving native owners."""
    if ROOT_RESOURCE_PLAN not in paths:return None,{},{}
    import commit_artifacts,compiled_graph
    from partial_compilation import frozen_file

    raw=frozen_file(working,ROOT_RESOURCE_PLAN,paths[ROOT_RESOURCE_PLAN]).read_bytes()
    value=commit_artifacts.decode(raw)
    candidates={row['path']:(suffix,row) for suffix,row in native_streams.routes('Configuration').items() if row['codec'] in ROOT_OPTIONS}
    if (not isinstance(value,dict) or value.keys()!={'schema','remove'} or type(value['schema']) is not int
            or value['schema']!=1 or not isinstance(value['remove'],dict) or value['remove'].keys()-candidates.keys()):
        raise ValueError('Invalid root resource removal plan')
    requested={}
    for name,version in value['remove'].items():
        if isinstance(version,str) and re.fullmatch('[0-9a-f]{32}00000000',version):
            version=str(uuid.UUID(bytes_le=bytes.fromhex(version[:32])))
        if not isinstance(version,str) or compiled_graph.identifier(version)!=version:
            raise ValueError('Invalid root resource version: '+name)
        requested[name]=version
    return raw,candidates,requested


def root_resource_removals(data,paths,working,*,plan=None,native_owner_ids=()):
    """Read explicit deletions bound to the current native stream versions."""
    raw,candidates,requested=root_resource_requests(paths,working) if plan is None else plan
    if raw is None:return None,{}
    root=data['root_id'];owner=data['objects'][root]
    known=root_resource_routes(data);removed={}
    for name,version in requested.items():
        suffix,candidate=candidates[name]
        keys={key for key in owner['entries'] if key.endswith(suffix)}
        if not keys:
            if any(object_resources.matches(candidate,path) for path in paths):
                raise ValueError('New root resource conflicts with removal plan: '+name)
            continue
        if len(keys)!=1:raise ValueError('Root resource has no unique supported source: '+name)
        key=keys.pop();entry=data['entries'][key];route=known.get(key)
        if route is None:
            if entry['owner_id']!=root or key.partition('.')[0] not in native_owner_ids:
                raise ValueError('Root resource has no unique supported source: '+name)
            codec=candidate['codec']
            route=dict(kind='Configuration',owner_id=root,codec=codec,path=name,option=ROOT_OPTIONS[codec])
        if entry['version']!=version:raise ValueError('Root resource version changed since removal was requested: '+name)
        outputs=set(entry['outputs'])
        if any(data['files'][path]['owner_ids']!=[root] for path in outputs):
            raise ValueError('Root resource has shared file ownership: '+name)
        if any(paths[path]['sha256']!=data['files'][path]['sha256'] for path in outputs&paths.keys()) or any(
                path not in outputs and object_resources.matches(route,path) for path in paths):
            raise ValueError('Root resource has competing local changes: '+name)
        removed[key]=dict(route,reason='explicit-root-resource')
    return raw,removed


def root_control_paths(review):
    from root_registration_edits import PLAN_FILE
    return ({PLAN_FILE} if review.get('root_registrations') else set()) | (
        {ROOT_RESOURCE_PLAN} if review.get('root_resource_removals') else set())


def verify_new_root_modules(routes,records,files):
    """Check full module text and the stock container companions."""
    import export_coverage,module_commit,xml_compare

    for key,route in routes.items():
        raw=records[key];text=export_coverage._module(raw)
        if (text is None or not module_commit.default_module_companions(module_commit.module_companions(raw))
                or not xml_compare.file_equal(route['path'],files[route['path']],text.encode('utf-8'))):
            raise ValueError('New root module differs from the whole BSL or has nonstandard companions: '+key)


def lifecycle(data,frozen,working,paths,*,root_additions=None,root_removals=None):
    """Infer explicit additions/clears, independently of bootstrap defaults."""
    from partial_compilation import frozen_file
    records,targets=declarations(data,frozen,working,paths)
    resources=object_resources.plan_records(records,targets,paths,entries=data['entries']);assets=native_streams.asset_owners(targets)
    supported={key for key in resources['whole'] if native_streams.bootstrap_route(assets,key) is not None}
    for key,route in (root_additions or {}).items():
        resources['routes'][key]=route
        for name in paths:
            if not object_resources.matches(route,name):continue
            if name in data['files'] or name in resources['files']:raise ValueError('New root resource file has an existing owner: '+name)
            resources['files'][name]=dict(owner_id=route['owner_id'],streams=[key],target_streams=[key])
        supported.add(key)
    raw={resources['routes'][key]['path']:frozen_file(working,resources['routes'][key]['path'],paths[resources['routes'][key]['path']]).read_bytes()
         for key in supported if object_resources.clears_as_removal(resources['routes'][key])}
    clearing=object_resources.clear_intents(resources,raw)&supported
    retired={**resources['retired'],**(root_removals or {})}
    added=supported-data['entries'].keys()-clearing;removed=(clearing&data['entries'].keys())|retired.keys()
    replacements=resources['replacements']
    recovered={key for key in supported&data['entries'].keys()-removed if not data['entries'][key]['outputs']
        and resources['routes'][key]['path'] not in data['files']}
    moves=object_resources.relocated_files(data,resources)
    if not added and not removed and not moves and not recovered and not replacements:return None
    keys=added|removed|recovered|replacements.keys();files={name:row for name,row in resources['files'].items() if set(row['streams'])&keys}
    replaced={moves.get(name,name) for key in removed|replacements.keys() for name in data['entries'][key]['outputs']}
    retired_files=object_resources.verify_retired_files(data,resources,frozen,working,paths)
    obsolete=object_resources.replaced_representation_files(data,resources,replacements,frozen,working,paths)
    retired_files.update(obsolete);replaced.update(obsolete)
    clear_paths={resources['routes'][key]['path'] for key in clearing}
    for name in files:
        if any(name!=primary and name.startswith(str(PurePosixPath(primary).with_suffix(''))+'/') for primary in clear_paths):
            raise ValueError('Empty resource has supplied companion files: '+name)
    proof=dict(new_streams={key:resources['routes'][key] for key in sorted(added)},
               removed_streams={key:retired[key] if key in retired else resources['routes'][key] for key in sorted(removed)})
    if recovered:proof['source_streams']={key:resources['routes'][key] for key in sorted(recovered)}
    if replacements:proof['replacement_streams']=replacements
    return dict(plan=proof,files=files,replaced=replaced,resources=resources,clearing=removed,retired_files=retired_files,renamed_paths=moves)


def source_documents(data,frozen,cf,keys):
    from partial_compilation import frozen_file
    import ibcmd_backend
    owners={data['entries'][key]['owner_id'] for key in keys};files={}
    for oid in owners:
        definition=data['objects'][oid]['definition']
        if definition is None:raise ValueError('Unrepresented resource owner has no source declaration: '+oid)
        name=definition['path'];files[name]=frozen_file(frozen,name,data['files'][name]).read_bytes()
    image=ibcmd_backend.read_records(cf,keys);planned=object_resources.routes(object_resources.xml_records(files))
    representations=object_resources.empty_source_files(files,keys,image)
    if any(key not in planned or planned[key]['path'] not in representations for key in keys):
        raise ValueError('Unrepresented resource is not a proven empty source; materialize a complete source export')
    return files,representations,image,planned,owners


def prove_sources(request,data,frozen,cf,keys,work):
    from types import SimpleNamespace
    import bootstrap_context,repository_cache
    files,representations,image,planned,owners=source_documents(data,frozen,cf,keys)
    selection=bootstrap_context.Selection(data,frozen,set(),representations)
    for oid in sorted(owners):selection.include(oid,'unrepresented resource source')
    context=SimpleNamespace(request=request,folder=work,image=image)
    proof=object_resources.verify_source(context,sorted(owners)[0],files,keys,selection=selection)
    descriptor=dict(cf_sha256=limits.file_digest(proof['compiled_cf']),
        source_records={key:repository_cache.digest(raw) for key,raw in sorted(image.items())},
        source_files={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw)) for name,raw in sorted(representations.items())})
    return descriptor,proof['compiled_cf'],{key:representations[planned[key]['path']] for key in keys}


def validate_source_proof(review,data,frozen,cf,directory):
    import ibcmd_backend,repository_cache
    keys=set(review.get('resource_lifecycle',{}).get('source_streams',{}))
    if not keys:
        if review.get('source_proof') is not None:raise ValueError('Unexpected unrepresented source proof')
        return
    files,representations,image,planned,_=source_documents(data,frozen,cf,keys)
    proof=review.get('source_proof');path=directory/'source-proof.cf'
    if (not isinstance(proof,dict) or path.is_symlink() or not path.is_file()
            or limits.file_digest(path)!=proof.get('cf_sha256')
            or proof.get('source_records')!={key:repository_cache.digest(raw) for key,raw in sorted(image.items())}
            or proof.get('source_files')!={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw)) for name,raw in sorted(representations.items())}):
        raise ValueError('Unrepresented source proof differs from current native source')
    inventory,_=ibcmd_backend.record_fingerprints(path);rebuilt=ibcmd_backend.read_records(path,keys&inventory.keys())
    for key in keys:
        if key not in rebuilt:
            if planned[key]['codec']=='Help':continue
            raise ValueError('Unrepresented source proof omitted a required stream: '+key)
        if not object_resources.source_values_equal(planned[key],image[key],rebuilt[key]):
            raise ValueError('Unrepresented source proof changed native values: '+key)


def bootstrap_files(data,frozen,files,plan):
    routes={**plan['new_streams'],**plan['removed_streams']}
    clearing={key for key,row in plan['removed_streams'].items() if not row.get('reason')}
    return object_resources.compilation_files(data,frozen,dict(routes=routes),files,clearing)


def omitted_resources(entries,expected,found,cleared):
    """Only a reviewed explicit clear with an absent native row can be omitted."""
    omitted=set()
    for key,route in cleared.items():
        if route.get('reason'):
            if key in entries:raise ValueError('Retired resource still has a native stream: '+key)
            continue
        path=route['path']
        if key in entries or path not in expected or not object_resources.empty_file(route,expected[path]):
            raise ValueError('Cleared resource still has native contents: '+key)
        if path not in found:omitted.add(path)
    return omitted


def empty_omissions(cf,entries,data,selected,expected,found,*,proofs=None,root_routes=None):
    """Prove existing empty representations against the compiled native state."""
    missing=set(expected)-set(found)
    if not missing:return set()
    import ibcmd_backend
    records={}
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        raw=expected.get(definition['path'])
        if raw is None:continue
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe empty resource owner XML')
        top=ET.fromstring(raw)
        if top.tag!=partial.export.Q+'MetaDataObject' or len(top)!=1 or top[0].get('uuid')!=oid:raise ValueError('Invalid empty resource owner declaration')
        records[oid]=dict(id=oid,**definition,node=top[0])
    routes={**object_resources.routes(records),**(root_routes or {})};bindings={};needed=set()
    for key,route in routes.items():
        name=route['path']
        if name not in missing or not object_resources.empty_file(route,expected[name]):continue
        if name in bindings:raise ValueError('Ambiguous empty resource stream: '+name)
        bindings[name]=dict(owner_id=route['owner_id'],streams=[key])
        if key in entries:needed.add(key)
    if not bindings:return set()
    image=ibcmd_backend.read_records(cf,needed) if needed else {}
    _,admitted=object_resources.normalize_empty_exports(dict(routes=routes,files=bindings),
        {name:expected[name] for name in bindings},{},image,records)
    if proofs is not None:
        for name in admitted:
            for key in bindings[name]['streams']:proofs.setdefault(key,set()).add(name)
    return set(admitted)


def root_resource_routes(data):
    root=data.get('root_id')
    record=data['objects'].get(root)
    if record is None:return {}
    rules=native_streams.routes('Configuration');result={}
    for key in record['entries']:
        entry=data['entries'][key]
        rule=rules.get('.'+key.partition('.')[2])
        if rule is None or entry['owner_id']!=root or entry['status']!='supported':continue
        option=ROOT_OPTIONS.get(rule['codec']);path=rule['path']
        if option is None or path not in entry['outputs']:continue
        route=dict(kind='Configuration',owner_id=root,codec=rule['codec'],path=path,option=option)
        if all(object_resources.matches(route,name) for name in entry['outputs']):result[key]=route
    return result


def opaque_root_routes(data):
    root=data['objects'].get(data.get('root_id'))
    return root_resource_routes(data) if root is not None and root['definition'] is None else {}


def needs_standalone_plan(data,frozen,working,paths):
    """Use the common resource adapter whenever a selected root includes .f."""
    from partial_compilation import frozen_file
    import xml_compare

    route=native_streams.routes('Configuration')['.f'];name=route['path']
    if name not in paths or name not in data['files']:return False
    if not any(row['codec']=='StandaloneContent' for row in root_resource_routes(data).values()):return False
    root=data['root_id'];definition=data['objects'][root]['definition']
    candidates={name}
    if definition is not None:
        candidates.update(path for path in paths if data['files'].get(path,{}).get('owner_ids')==[root])
    for path in candidates:
        before=data['files'][path];after=paths[path]
        if (before['sha256']!=after['sha256']
                and not xml_compare.file_equal(path,frozen_file(frozen,path,before).read_bytes(),frozen_file(working,path,after).read_bytes())):
            return True
    return False


def opaque_root_references(data,read,keys,platform):
    """Read known structured streams using the actual native root feature."""
    import external_dependencies,native_configuration_reader as root_reader,native_metadata

    root=data['root_id'];image=read(set(keys)|{root})
    documents=native_metadata.Parser(image[root].decode('utf-8-sig')).documents()
    common=root_reader.contained_objects(documents,root,platform)[root_reader.ROOT_FEATURE_CLASS]
    owner=dict(kind='Configuration',object_id=root);assets={root:owner,common:owner}
    return {key:external_dependencies.stream_references('Configuration',root,image[root],{key:image[key]},assets)
            for key in keys}


def root_reference_delta(retargeted,links):
    result={}
    for key,identities in sorted(retargeted.items()):
        if key not in links:raise ValueError('Missing recompiled root resource: '+key)
        before,after=links[key]
        if not set(identities)<=before or set(identities)&after:
            raise ValueError('Retired metadata identity remains in a recompiled root resource: '+key)
        result[key]=dict(before=sorted(before-after),after=sorted(after-before))
    return result


def opaque_root_scope(data,frozen,working,snapshot,compound,*,retargeted=()):
    """Select whole, already represented root streams for a structural build."""
    from partial_compilation import frozen_file,opaque_root_option
    import xml_compare

    root=data['root_id'];routes=opaque_root_routes(data);keys_by_path={}
    for key in routes:
        for path in data['entries'][key]['outputs']:keys_by_path.setdefault(path,[]).append(key)
    for path,key in compound['bindings'].items():
        if key in routes:keys_by_path.setdefault(path,[]).append(key)
    selected={key for key in compound['omitted'].values() if key in routes}|set(retargeted)
    for path,current in snapshot.items():
        row=compound['files'].get(path)
        if row is None or root not in row['owner_ids'] or current['sha256']==row.get('sha256'):continue
        source=frozen_file(frozen,path,data['files'][path]).read_bytes() if path in data['files'] else b''
        target=frozen_file(working,path,current).read_bytes()
        if xml_compare.file_equal(path,source,target):continue
        keys=keys_by_path.get(path,())
        if row['owner_ids']!=[root] or len(keys)!=1 or opaque_root_option(routes,keys[0],path) is None:
            raise ValueError('Structural change has no verified root resource route: '+path)
        if routes[keys[0]]['codec']=='Module' and len(target)>limits.get('module_bytes'):
            raise ValueError('Partial module exceeds module_bytes')
        selected.add(keys[0])
    paths=set()
    for key in selected:
        primary=routes[key]['path']
        if primary not in snapshot:raise ValueError('Materialize the whole root resource: '+primary)
        paths.update(path for path in snapshot if key in keys_by_path.get(path,()))
    return sorted(selected),paths


def resolve(data,frozen,paths,*,allow_unknown=False,target_routes=None,renamed_paths=None):
    from partial_compilation import frozen_file
    records={}
    for oid,row in data['objects'].items():
        definition=row.get('definition')
        if not definition or definition['path'] not in paths:continue
        name=definition['path'];node=partial.metadata(frozen_file(frozen,name,data['files'][name]),oid)
        records[oid]=dict(id=oid,**definition,node=node)
    routes=object_resources.routes(records) if target_routes is None else target_routes
    routes={**routes,**opaque_root_routes(data)}
    assets={key.partition('.')[0]:dict(kind=row['kind']) for key,row in routes.items()}
    routes={key:row for key,row in routes.items() if key in data['entries']
            and native_streams.bootstrap_route(assets,key) is not None
            and (row['codec'] in ('Help','Picture','Flowchart') or row['codec']=='Template' and row['path'].endswith('.xml'))}
    whole={key:row for key,row in routes.items() if row['path'] in paths}
    prefixes={}
    for key,row in whole.items():prefixes.setdefault(str(PurePosixPath(row['path']).with_suffix('')),set()).add(key)
    renamed_paths=renamed_paths or {};bindings={};rows={};omitted={}
    for name,row in data['files'].items():
        target=renamed_paths.get(name,name)
        if target in rows:raise ValueError('Compound resource has conflicting relocated source files: '+target)
        rows[target]=row
    for name in sorted(set(paths)-rows.keys()):
        keys=set().union(*(prefixes.get(str(parent),set()) for parent in PurePosixPath(name).parents))
        if not keys:continue
        if len(keys)!=1:raise ValueError('Ambiguous partial compound resource: '+name)
        key=keys.pop();owner=whole[key]['owner_id'];partial.relative(name)
        rows[name]=dict(owner_ids=[owner]);bindings[name]=key
    for key,route in whole.items():
        for source in data['entries'][key]['outputs']:
            name=renamed_paths.get(source,source)
            if name in paths or name==route['path']:continue
            if not object_resources.matches(route,name):continue
            if data['files'][source]['owner_ids']!=[route['owner_id']]:raise ValueError('Shared partial compound resource: '+name)
            frozen_file(frozen,source,data['files'][source])
            omitted[name]=key;rows.pop(name)
    virtual=dict(data,files=rows)
    if allow_unknown:
        allowed=partial_form_files.modules(virtual)
        known={name for name in paths if name in rows or name in allowed}
        rows=partial_form_files.file_rows(virtual,known)
    else:rows=partial_form_files.file_rows(virtual,paths)
    return dict(files=rows,bindings=bindings,omitted=omitted,routes=whole)


def apply_submission(data,submitted,frozen):
    """Project verified whole-file ownership for frozen basis/refresh checks."""
    view=resolve(data,frozen,submitted)
    for name,row in submitted.items():
        if row['owner_ids']!=view['files'][name]['owner_ids']:raise ValueError('Submitted partial file ownership changed: '+name)
    for name,key in view['omitted'].items():
        data['files'].pop(name);data['entries'][key]['outputs'].remove(name)
    modules=partial_form_files.modules(data)
    for name,row in submitted.items():
        if name in data['files']:continue
        key=view['bindings'].get(name)
        if key is None:_,key=modules[name]
        data['files'][name]=copy.deepcopy(row);data['entries'][key]['outputs'].append(name)


def restore_empty_files(cf,current,reference,received,submitted,pending,source):
    """Retain whole empty files after proving absent or actually empty rows."""
    from partial_compilation import frozen_file
    import ibcmd_backend
    candidates={name:row for name,row in reference['files'].items() if name not in current['files']}
    owners={oid for row in candidates.values() for oid in row['owner_ids']};records={}
    for oid in owners:
        definition=current['objects'].get(oid,{}).get('definition')
        if not definition:continue
        name=definition['path'];node=partial.metadata(frozen_file(received,name,current['files'][name]),oid)
        records[oid]=dict(id=oid,**definition,node=node)
    total=sum(row['bytes'] for row in current['files'].values())
    root_routes={key:route for key,route in opaque_root_routes(reference).items() if key in current['entries']}
    for key,route in {**object_resources.routes(records),**root_routes}.items():
        name=route['path'];row=candidates.get(name)
        if row is None:continue
        if row['owner_ids']!=[route['owner_id']]:raise ValueError('Ambiguous empty resource ownership')
        entry=current['entries'].get(key)
        if entry is not None:
            if entry['owner_id']!=route['owner_id']:raise ValueError('Empty resource native owner changed')
            if entry['outputs']:continue
        root=pending/'submitted' if name in submitted else source/'xml';selected=submitted.get(name,row)
        raw=frozen_file(root,name,selected).read_bytes()
        if not object_resources.empty_file(route,raw):continue
        image=ibcmd_backend.read_records(cf,{key}) if entry is not None else {}
        resources=dict(routes={key:route},files={name:dict(owner_id=route['owner_id'],streams=[key])})
        _,admitted=object_resources.normalize_empty_exports(resources,{name:raw},{},image,records)
        if admitted!=[name]:raise ValueError('Empty resource representation has no native proof: '+name)
        if len(current['files'])+1>limits.get('export_files') or total+len(raw)>limits.get('export_total_bytes'):
            raise ValueError('Empty resource representations exceed export limits')
        if (received/name).exists():raise ValueError('Unreported empty resource file: '+name)
        partial.copy_files(root,received,{name:selected});current['files'][name]=dict(selected);total+=len(raw)
        if entry is not None:entry.update(status='supported',outputs=[name],reason='Verified empty native resource')


def restore_incoming_empty_modules(current,received,streams,verified_empty):
    """Keep cleared native modules editable when the exporter omits empty BSL."""
    from export_snapshot import write_files
    from repository_cache import digest

    modules={key:streams[key]['path'] for key in verified_empty if streams[key]['codec']=='Module'}
    if not modules:return
    if len(current['files'])+len(modules)>limits.get('export_files'):
        raise ValueError('Empty resource representations exceed export limits')
    write_files(received,{path:b'' for path in modules.values()},exclusive=True)
    empty_sha=digest(b'');root=current['root_id']
    for key,path in modules.items():
        current['files'][path]=dict(bytes=0,sha256=empty_sha,owner_ids=[root])
        current['entries'][key].update(status='supported',outputs=[path],reason='Verified empty native BSL')
