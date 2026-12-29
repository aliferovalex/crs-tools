"""Whole-file resource ownership for addressed compilation, never a writer."""
from crs_tools.storage.frozen_inputs import frozen_bytes, relative as relative_path
from pathlib import Path,PurePosixPath
import uuid,base64
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.metadata.native_asset_owners import companion_directory, has_companions, matches, module_binary_path, routes
from crs_tools.changes import object_changes
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import xml_compare
from crs_tools.changes.external_dependencies import rebound_identities, rebinding_identities, retired_identities, retargeted
from crs_tools.exports import configuration_inventory
from crs_tools.exports.export_snapshot import xml_records


def source_map(context,key):
    context.declaration(key);definition=context.data['objects'][key]['definition']
    node=partial.metadata(context.frozen/definition['path'],key)
    assets=native_asset_owners.asset_owners({key:dict(id=key,**definition,node=node)});result={}
    for name in context.rows[key]['externals']:
        owner,suffix=name.split('.',1);asset=assets.get(owner)
        if asset is None:continue
        rule=native_streams.routes(asset['kind']).get('.'+suffix)
        if rule is None:continue
        path=native_streams.export_path(asset,rule);result[path]=name
        if rule['codec']=='ManagedForm':result[str(PurePosixPath(path).with_suffix('')/'Module.bsl')]=name
    return result,assets


def read_source(context,key,keys):
    from crs_tools.changes import external_dependencies
    from crs_tools.changes import metadata_references
    from crs_tools.exports import object_xml_changes
    from crs_tools.formats import native_metadata as native
    context.read(set(keys)|{key});_,assets=source_map(context,key)
    definition=context.data['objects'][key]['definition']
    for suffix,route in native_streams.routes(definition['kind']).items():
        stream=key+suffix;codec=route['codec']
        if codec=='ManagedForm' and stream in context.rows[key]['externals']:
            context.read({stream})
        if stream in keys:
            metadata_references.resource_predefined_context(key,definition['kind'],codec,stream,context.objects,
                                                           context.image,context.request['platform'],context.read)
    style_owners=native_asset_owners.named_style_owners(context.data['objects'],context.root)
    found=external_dependencies.stream_references(definition['kind'],key,context.image[key],{name:context.image[name] for name in keys},{**style_owners,**assets},partial=True)
    features={native.val(value):owner for owner,docs in context.objects.items() for value in docs[0][13][1:]}
    for value in found:
        owner=value if value in context.objects else features.get(value)
        if owner is not None:
            context.prerequisites(owner);context.source_dependencies.setdefault(key,set()).add(owner)
    unresolved=found-context.objects.keys()-features.keys()
    if unresolved and definition['kind'] in ('CommonForm','Form') and set(keys)=={key+'.0'}:
        # Control classes and action IDs are not generated reference types.
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader
        unresolved.intersection_update(metadata_type_references.type_ids(native_form_reader.bundle(context.image[key+'.0'])))
        if unresolved:
            from crs_tools.changes import native_input_context
            owners=native_input_context.source_type_owners(context,key,unresolved)
            context.source_dependencies.setdefault(key,set()).update(owners.values())
            unresolved.difference_update(owners)
    if unresolved:
        # Resource TypeIds name generated identities rather than metadata UUIDs.
        # The coherent descriptor identifies their possible owners. Read only
        # these linked declarations and prove the exact native generated IDs.
        from crs_tools.metadata import compiled_graph
        records={}
        for owner in native.metadata_relations(context.objects[key][0][14]):
            if owner not in context.objects or owner in (key,context.root):continue
            context.declaration(owner);row=context.data['objects'][owner];definition=row['definition']
            records[owner]=dict(id=owner,**definition,parent_id=row['parent_id'],node=partial.metadata(context.frozen/definition['path'],owner))
        index=compiled_graph.TypeIndex(records,context.image,context.request['platform'],context=context.objects)
        context.source_dependencies.setdefault(key,set()).update(owner for value in unresolved if (owner:=index.owner_for_generated(value)) is not None)
    files=object_xml_changes.export(Path(context.request['executable']),context.request['platform'],context.sources(),key,
        context.folder/('asset-'+uuid.uuid4().hex),selected_assets=keys,verify_form_owner=True,
        diagnostic_verifier=lambda files,names:verify_source(context,key,files,names))
    context.store_assets(key,files,keys)
    return files


def read_replacement_sources(context,owner,keys,resources):
    """Read whole replacement sources, allowing a proved omitted PVR file."""
    from crs_tools.exports.export_coverage import OmittedPredefinedExport

    try:
        read_source(context,owner,keys)
    except OmittedPredefinedExport as error:
        stream=error.stream
        route=resources['routes'].get(stream,{})
        previous=resources['prior_routes'].get(stream,{})
        if (stream not in keys or stream not in resources['whole'] or route.get('owner_id')!=owner
                or previous.get('path')!=error.path):
            raise
        proof=calculation_source_proof(route,stream,context.rows[owner]['externals'][stream],context.image[stream])
        if proof is None:raise
        if remaining:=keys-{stream}:
            read_source(context,owner,remaining)
        target=route['path']
        if target!=error.path:proof['source_path']=error.path
        return {target:proof}
    return {}


def calculation_source_proof(route,stream,version,raw):
    """Prove nonempty native input independently of an omitted XML file."""
    import hashlib
    from crs_tools.metadata import native_predefined_reader

    kind='ChartOfCalculationTypes'
    owner=route.get('owner_id')
    if route.get('kind')!=kind or route.get('codec')!='Predefined' or owner is None:
        return None
    if stream!=owner+native_predefined_reader.FAMILIES[kind][1] or not version or not native_predefined_reader.read(raw,kind):
        return None
    return dict(object_id=owner,stream=stream,version=version,sha256=hashlib.sha256(raw).hexdigest())


def equivalent_compound_move(rule,outputs,targets,moves,unchanged):
    """Prove a complete one-to-one move without native references to rebind."""
    return (bool(outputs) and has_companions(rule)
            and native_streams.route_role(rule) not in native_streams.STRUCTURED_ROLES
            and len(outputs)==len(targets) and {moves.get(old) for old in outputs}==set(targets)
            and all(unchanged(old) for old in outputs))


def complete_moved_streams(owners,source,target,baseline,submitted,bindings):
    """Return original stream keys for verified whole bundles of relocated owners."""
    if not owners:return set()
    before=routes({oid:source[oid] for oid in owners},allow_route=lambda _,rule:has_companions(rule))
    after=routes({oid:target[oid] for oid in owners},allow_route=lambda _,rule:has_companions(rule))
    retained=set()
    for key in before.keys() & after.keys():
        prior=before[key];current=after[key];oid=prior['owner_id']
        if (oid!=current['owner_id'] or prior['codec']!=current['codec']
                or prior['path']==current['path'] or bindings.get(prior['path'])!=key):continue
        old=source[oid];new=target[oid]
        outputs={path for path in old['files'] if matches(prior,path)}
        targets={path for path in new['files'] if matches(current,path)}
        moves={path:name for name,path in configuration_inventory.relocated_files(old,new).items()}
        def unchanged(path):
            return (bindings.get(path)==key and configuration_inventory.file_equal(
                moves[path],baseline,submitted,before_name=path))
        if equivalent_compound_move(current,outputs,targets,moves,unchanged):retained.add(key)
    return retained


class RouteIndex:
    """Narrow path candidates without discarding colliding stream keys."""
    def __init__(self, routes, *, companions_only=False):
        self.routes = routes
        self.exact = {}
        self.directories = {}
        for key, route in routes.items():
            if has_companions(route):
                directory = companion_directory(route)
                self.directories.setdefault(directory, []).append(key)
            if not companions_only:
                path = route['path']
                self.exact.setdefault(path, []).append(key)
                if route['codec'] == 'Module':
                    self.exact.setdefault(module_binary_path(path), []).append(key)

    def matching(self, name):
        candidates = set(self.exact.get(name, ()))
        if self.directories:
            for parent in PurePosixPath(name).parents:
                candidates.update(self.directories.get(parent, ()))
        return {key for key in candidates if matches(self.routes[key], name)}


def standalone_declaration(context,owner,snapshot):
    """Use the verified owner only for complete resources with canonical paths."""
    definition=context.data['objects'][owner]['definition']
    path=definition['path']
    if owner==context.root or path in snapshot:
        return {}
    if definition['kind']!='WSReference' and not any(native_streams.standalone_input(name) for name in snapshot):
        return {}
    record=dict(id=owner,**definition,node=partial.metadata(context.frozen/path,owner))
    available=routes({owner:record},standalone=True)
    require_ws_definition(available.values(),snapshot)
    selected=[route for route in available.values() if route['path'] in snapshot]
    if not selected or not all(any(matches(route,name) for route in selected) for name in snapshot):
        return {}
    if declaration_owners(context,{path}).get(path)!=owner:
        raise ValueError('Addressed resource does not belong to selected owner: '+path)
    return {path:context.data['files'][path]}


def require_ws_definition(routes,snapshot):
    for route in routes:
        if route['codec']=='WSDefinition' and route['path'] not in snapshot and any(matches(route,name) for name in snapshot):
            raise ValueError('Materialize the whole WSReference definition: '+route['path'])


def omitted_declarations(context, snapshot):
    """Find candidate paths for whole resources before proving their registrations."""
    candidates={name.rpartition('/Ext/')[0]+'.xml' for name in snapshot if native_streams.standalone_input(name)}
    modules={name:route[0] for name in snapshot if (route:=native_streams.module_source_path(name))}
    candidates.update(modules.values())
    candidates.difference_update(snapshot)
    candidates.discard('Configuration.xml')
    return declaration_owners(context,candidates) if candidates else {},modules


def declaration_owners(context,paths):
    """Resolve export paths without letting duplicate declarations shadow an owner."""
    owners={}
    for oid,row in context.data['objects'].items():
        declaration=row['definition']
        if not declaration or declaration['path'] not in paths:
            continue
        path=declaration['path']
        if path in owners:
            raise ValueError('Ambiguous addressed resource declaration: '+path)
        owners[path]=oid
    return owners


def addressed_predefined_resources(context,values,removed,*,read=None):
    """Find whole XML streams using the pinned graph and typed source slots."""
    from crs_tools.metadata import metadata_identifiers
    from crs_tools.formats import native_metadata as native
    from crs_tools.changes import predefined_rebinding

    if not values:
        return {}
    providers={row['owner_id'] for row in values.values()}
    classes=metadata_identifiers.class_labels()
    codecs={}
    for oid,docs in context.objects.items():
        kind=classes.get(native.val(docs[0][2]),'')
        routes=predefined_rebinding.xml_resource_routes(kind)
        if oid in removed or not routes or not providers & native.metadata_relations(docs[0][14]).keys():
            continue
        codecs.update((oid+suffix,rule['codec']) for suffix,rule in routes if oid+suffix in context.data['entries'])
    if not codecs:
        return {}
    identities=tuple(row['before'].encode('ascii') for row in values.values())
    return {key:(codecs[key],refs) for key,raw in (read or context.read)(codecs.keys()).items() if any(value in raw for value in identities)
            and (refs:=predefined_rebinding.xml_resource_references(codecs[key],raw,values))}


def addressed_predefined_consumers(context,values,removed,platform,*,read=None):
    """Find both rowset and XML consumers in the same pinned source inventory."""
    from crs_tools.changes import predefined_rebinding

    read=read or context.read
    data=context.data
    affected=predefined_rebinding.affected_source_resources(values,data['objects'],data['entries'],
        context.iter_bodies,read,platform,removed=removed)
    resources=addressed_predefined_resources(context,values,removed,read=read)
    return {key:('Predefined',refs) for key,refs in affected.items()}|resources


def addressed_predefined_inputs(context,structure,unavailable_sources):
    """Freeze unchanged declarations and resources affected by submitted provider values."""
    from crs_tools.metadata import native_predefined_reader
    from crs_tools.runtime import platform_profiles
    from crs_tools.changes import predefined_rebinding
    platform=context.request['platform']
    if not platform_profiles.legacy(platform):
        return {},{},{},{}
    data=context.data
    targets={oid:record for oid,record in structure['records'].items()
             if oid in data['objects'] and record['kind'] in native_predefined_reader.FAMILIES}
    files=structure['files']
    providers={}
    for key,route in routes(targets,codecs={'Predefined'}).items():
        if key not in data['entries'] or route['path'] not in files:
            continue
        oid=route['owner_id']
        record=data['objects'][oid]['definition']
        path=record['path']
        providers[oid]=dict(id=oid,**record,node=partial.metadata_xml(frozen_bytes(context.frozen,path,data['files'][path]),oid))
    values=predefined_rebinding.changes(providers,targets,data['entries'],files,context.read)
    removed=set(structure['plan']['removed_ids'])
    bodies=predefined_rebinding.dependent_source_bodies(values,context.objects,context.iter_bodies,
        excluded=structure['records'].keys()|removed)
    affected=addressed_predefined_consumers(context,values,removed,platform)
    declarations,resources,proofs={},{},{}
    for oid,refs in bodies.items():
        context.declaration(oid)
        path=data['objects'][oid]['definition']['path']
        raw=frozen_bytes(context.frozen,path,data['files'][path])
        predefined_rebinding.verify_unchanged_declaration(path,raw,refs,values)
        declarations[path]=raw
    for key,(codec,refs) in affected.items():
        oid=data['entries'][key]['owner_id']
        context.declaration(oid)
        definition=data['objects'][oid]['definition']
        path=definition['path']
        raw=frozen_bytes(context.frozen,path,data['files'][path])
        record=dict(id=oid,**definition,node=partial.metadata(context.frozen/path,oid))
        route=routes({oid:record},codecs={codec}).get(key)
        if route is None:
            raise ValueError('Affected predefined resource has no verified route: '+key)
        name=route['path']
        target=structure['plan'].get('renamed_paths',{}).get(name,name)
        if target in files and unavailable_sources.get(target,{}).get('stream')==key:
            continue
        if name not in data['entries'][key]['outputs']:
            read_source(context,oid,{key})
        if codec!='Predefined':
            outputs=set(data['entries'][key]['outputs'])
            if name not in outputs or any(data['files'][output]['owner_ids']!=[oid] for output in outputs):
                raise ValueError('Affected XML resource differs from its source binding: '+name)
            previous={output:frozen_bytes(context.frozen,output,data['files'][output]) for output in outputs}
            if any(output in files and not xml_compare.file_equal(output,raw,files[output]) for output,raw in previous.items()):
                continue
            predefined_rebinding.verify_unchanged_declaration(name,previous[name],refs,values)
            if path not in files and oid not in structure['records']:
                declarations[path]=raw
            resources.update((output,(oid,raw)) for output,raw in previous.items())
            proofs[key]=dict(owner_id=oid,path=name,codec=codec)
            continue
        if data['entries'][key]['outputs']!=[name] or data['files'].get(name,{}).get('owner_ids')!=[oid]:
            raise ValueError('Affected predefined resource differs from its source binding: '+name)
        original=frozen_bytes(context.frozen,name,data['files'][name])
        if target in files and not xml_compare.file_equal(target,original,files[target]):
            continue
        if any(values[ref]['after'] is None for ref in refs):
            if record['kind']=='ChartOfCalculationTypes':
                raise ValueError('Predefined calculation resource retains a deleted item: '+name)
            raise ValueError('Predefined account retains a deleted subkonto name: '+name)
        if path not in files and oid not in structure['records']:
            declarations[path]=raw
        resources[name]=oid,original
        proofs[key]=dict(owner_id=oid,path=target)
    return declarations,resources,proofs,bodies


def plan(context,definitions,snapshot):
    """Candidate paths select reads; native export proves actual file bindings."""
    records={}
    for key in definitions:
        context.declaration(key);definition=context.data['objects'][key]['definition']
        records[key]=dict(id=key,**definition,node=partial.metadata(context.frozen/definition['path'],key))
    result=plan_records(records,definitions,snapshot,entries=context.data['entries'])
    require_ws_definition(result['routes'].values(),snapshot)
    return result


def opaque_interfaces(plan):
    return {key:row for key,row in plan.get('command_interface_context',{}).items() if row.get('opaque')}


def opaque_rights(plan):
    return {key:row for key,row in plan.get('role_rights_context',{}).items() if row.get('opaque')}


def compiler_resource_routes(plan):
    return opaque_interfaces(plan)|opaque_rights(plan)|plan.get('opaque_exchange_plan_content',{})


def opaque_reference_retargets(plan):
    resources=compiler_resource_routes(plan)
    return {key:sorted(row['references']) for key,row in plan.get('resource_reference_retargets',{}).items()
            if key in resources}


def opaque_resource_routes(plan):
    return (plan.get('opaque_help_streams',{})|plan.get('opaque_form_modules',{})
            |plan.get('opaque_template_streams',{})|plan.get('opaque_index_streams',{})
            |plan.get('native_module_removal_routes',{})|compiler_resource_routes(plan))


def opaque_resource_owners(plan):
    return ({row['owner_id'] for row in opaque_resource_routes(plan).values()}
            |plan.get('native_subsystem_content_retargets',{}).keys())


def plan_records(records,definitions,snapshot,*,entries=None):
    """The same path/stream contract for addressed snapshots or a frozen CF."""
    prior=routes(records);future=routes(definitions)
    # Also recognize existing source paths while the whole metadata selects a
    # different resource representation. A final full export must justify it.
    before = RouteIndex(prior)
    after = RouteIndex(future)
    bindings={};requested=set()
    for name in snapshot:
        target = after.matching(name)
        found = target | before.matching(name)
        if found:
            selected=target or found;active=future if target else prior
            owners={active[key]['owner_id'] for key in selected}
            if len(owners)!=1:raise ValueError('Addressed file has ambiguous native resource ownership: '+name)
            bindings[name]=dict(owner_id=owners.pop(),streams=sorted(selected),target_streams=sorted(target));requested.update(found)
    whole={key for key in requested if key in future and future[key]['path'] in snapshot}
    result=dict(routes=future,prior_routes=prior,requested=requested,whole=whole,files=bindings)
    if entries is not None:
        result['retired']=retired_streams(records,definitions,entries)
        result['replacements']=representation_changes(records,definitions,result,entries)
    return result


def scoped_module_paths(data,frozen,resources,selected,expected,*,root_routes=None):
    """Find changed whole BSL files with the same bound source and target key."""
    before={**resources['prior_routes'],**(root_routes or {})}
    after={**resources['routes'],**(root_routes or {})}
    paths={};baseline={}
    for key in selected & data['entries'].keys() & before.keys() & after.keys():
        source,target=before[key],after[key]
        old,name=source['path'],target['path']
        entry=data['entries'][key]
        if (source['codec']!='Module' or target['codec']!='Module'
                or source['owner_id']!=entry['owner_id'] or target['owner_id']!=entry['owner_id']
                or old not in entry['outputs'] or old not in data['files'] or name not in expected):
            continue
        raw=frozen_bytes(frozen,old,data['files'][old])
        if not xml_compare.file_equal(name,raw,expected[name]):
            paths[key]=(old,name)
            baseline[old]=raw
    return paths,baseline


def retire_verified_resources(context, definitions, snapshot, resources, removals):
    """Confirm complete removals against the addressed source and target."""
    for key, proof in removals.items():
        owner = proof['owner_id']
        prior = resources['prior_routes'].get(key)
        target = resources['routes'].get(key)
        if (owner not in definitions or prior is None or target is None
                or prior['owner_id'] != owner or prior != dict(target, path=prior['path'])
                or not clears_as_removal(prior)
                or key in resources['requested']
                or context.rows[owner]['externals'].get(key) != proof['version']):
            raise ValueError('Historical resource no longer matches its pinned source and target: '+key)
        read_source(context, owner, {key})
        entry = context.data['entries'][key]
        paths = sorted(entry['outputs'])
        if (entry['owner_id'] != owner or paths != proof['files'] or prior['path'] not in paths
                or set(paths) & snapshot.keys()):
            raise ValueError('Historical resource removal differs from its verified current files: '+key)
        resources['retired'][key] = dict(prior, reason='historical-absence')


def retired_streams(records,definitions,entries):
    """A removed inline identity retires all its real source stream keys."""
    before=native_asset_owners.asset_owners(records);after=native_asset_owners.asset_owners(definitions)
    retired=before.keys()-after.keys();prior=routes(records);result={}
    for identity in retired:
        if before[identity]['kind']=='Configuration':raise ValueError('Cannot remove the configuration stream feature identity')
    for key,entry in entries.items():
        identity,separator,_=key.partition('.')
        if not separator or identity not in retired:continue
        owner=before[identity]
        if entry['owner_id']!=owner['object_id']:raise ValueError('Retired feature stream has another native owner: '+key)
        route=prior.get(key,dict(owner_id=owner['object_id'],path=None,codec='Opaque',kind=owner['kind']))
        result[key]=dict(route,reason='retired-feature')
    return result


def reoccupied_outputs(data,resources,*,moves=None):
    """Release an output only when another verified stream under the same owner claims it."""
    reused=set()
    checked={}
    origins={new:old for old,new in (moves or {}).items()}
    routes=None
    for key,prior in resources.get('retired',{}).items():
        if prior.get('reason')!='retired-feature':continue
        entry=data['entries'][key]
        for path in entry['outputs']:
            binding=resources['files'].get(path)
            if binding is None and path in origins:
                # A sparse input can retain a moved module from its own frozen stream.
                if routes is None:routes=RouteIndex(resources['routes'])
                candidates=routes.matching(path)
                if len(candidates)==1:
                    incoming,=candidates
                    source=data['entries'].get(incoming)
                    if (source and source.get('status')=='supported'
                            and origins[path] in source['outputs']):
                        binding=dict(owner_id=source['owner_id'],target_streams=[incoming])
            targets=binding.get('target_streams',()) if binding else ()
            if not targets:continue
            owner=entry['owner_id']
            if owner not in checked:
                claims={}
                for stream in data['objects'][owner]['entries']:
                    for output in data['entries'][stream]['outputs']:
                        claims.setdefault(output,set()).add(stream)
                checked[owner]=claims
            route=resources['routes'].get(targets[0]) if len(targets)==1 else None
            if (not route or key in targets or checked[owner].get(path)!={key}
                    or data['files'][path]['owner_ids']!=[owner] or binding['owner_id']!=owner
                    or prior['owner_id']!=owner or route['owner_id']!=owner
                    or not prior.get('path') or not matches(prior,path) or not matches(route,path)):
                raise ValueError('Ambiguous retired resource output: '+path)
            reused.add(path)
    return reused


def retired_files(data,resources):
    """Old files survive only when a target resource claims the same path."""
    claimed={name for name,row in resources['files'].items() if row.get('target_streams',set(row['streams']) & resources['routes'].keys())}
    return {name for key in resources.get('retired',{}) for name in data['entries'][key]['outputs']}-claimed


def representation_changes(records,definitions,resources,entries):
    """A whole template declaration selects its representation, not its suffix."""
    before=native_asset_owners.asset_owners(records);after=native_asset_owners.asset_owners(definitions);result={}
    field=partial.Q+'Properties/'+partial.Q+'TemplateType'
    for key in resources['whole'] & entries.keys():
        route=resources['routes'][key];identity=key.partition('.')[0]
        if route['codec']!='Template' or identity not in before or identity not in after:continue
        if before[identity]['node'].findtext(field)!=after[identity]['node'].findtext(field):result[key]=route
    return result


def replaced_representation_files(data,resources,replacements,frozen,working,snapshot):
    """Only files unclaimed by the target representation become obsolete."""
    claimed={name for name,row in resources['files'].items() if row.get('target_streams')}
    obsolete=set()
    for key,route in replacements.items():
        before=resources['prior_routes'][key]
        for name in data['entries'][key]['outputs']:
            raw=frozen_bytes(frozen,name,data['files'][name])
            relative=PurePosixPath(name).relative_to(PurePosixPath(before['path']).parent)
            projected=str(PurePosixPath(route['path']).parent/relative)
            for candidate in {name,projected}-claimed:
                obsolete.add(candidate)
                if candidate in snapshot:
                    actual=frozen_bytes(working,candidate,snapshot[candidate])
                    if not xml_compare.file_equal(candidate,raw,actual):raise ValueError('Obsolete resource representation has competing local edits: '+candidate)
    return obsolete


def relocated_files(data,resources):
    """Map actual files through stable stream identities and representations."""
    result={};owners={}
    for name,row in data['files'].items():
        for oid in row['owner_ids']:owners.setdefault(oid,[]).append(name)
    for key,before in resources.get('prior_routes',{}).items():
        after=resources['routes'].get(key)
        if after is None or key in resources.get('retired',{}) or before['path']==after['path']:continue
        if before['owner_id']!=after['owner_id']:raise ValueError('Existing native stream UUID cannot move to another metadata owner: '+key)
        if (before['codec'],before['kind'],PurePosixPath(before['path']).suffix)!=(after['codec'],after['kind'],PurePosixPath(after['path']).suffix):continue
        if before.get('template_type')!=after.get('template_type'):continue
        source_dir=companion_directory(before)
        target_dir=companion_directory(after)
        for name in owners.get(before['owner_id'],()):
            if not matches(before,name):continue
            if name==before['path']:target=after['path']
            elif before['codec']=='Module':target=module_binary_path(after['path'])
            else:
                target=(target_dir/PurePosixPath(name).relative_to(source_dir)).as_posix()
                if not matches(after,target):raise ValueError('Unmapped relocated resource file: '+name)
            relative_path(target)
            if name in result and result[name]!=target:raise ValueError('Conflicting relocated resource file: '+name)
            result[name]=target
    return result


def verify_retired_files(data,resources,frozen,working,snapshot):
    names=retired_files(data,resources)
    for name in names & snapshot.keys():
        before=frozen_bytes(frozen,name,data['files'][name]);after=frozen_bytes(working,name,snapshot[name])
        if not xml_compare.file_equal(name,before,after):raise ValueError('Retired feature has competing local file edits: '+name)
    return names


def replaced_files(context,resources,definitions):
    """Only an explicitly supplied whole primary file authorizes omissions."""
    result=set();moves=relocated_files(context.data,resources)
    for key in resources['whole']:
        entry=context.data['entries'].get(key)
        if entry is None:continue
        owner=entry['owner_id'];old=context.data['objects'][owner]['definition']['path'];new=definitions[owner]['path']
        for name in entry['outputs']:
            if name in moves:result.add(moves[name])
            elif old!='Configuration.xml' and name.startswith(old[:-4]+'/'):result.add(new[:-4]+name[len(old)-4:])
            else:result.add(name)
    return result


def retained_form_modules(context,resources,snapshot,*,removed=()):
    """Keep the original BSL when a whole form layout is submitted by itself."""
    kept={}
    for key in resources['whole'] & resources['prior_routes'].keys():
        target=resources['routes'][key]
        if target['codec']!='ManagedForm':continue
        prior=resources['prior_routes'][key]
        old=prior['path'].removesuffix('.xml')+'/Module.bsl'
        new=target['path'].removesuffix('.xml')+'/Module.bsl'
        if old in context.data['entries'][key]['outputs'] and new not in snapshot:
            row=context.data['files'][old]
            if row['owner_ids']!=[target['owner_id']]:
                raise ValueError('Form module differs from verified layout ownership: '+old)
            if (target['owner_id'], old) in removed:
                continue
            kept[new]=target['owner_id'],frozen_bytes(context.frozen,old,row)
    return kept


def changed(context,resources,structure,*,projected_indexes=()):
    """Text/bundle changes; retired native links are handled by retargeted."""
    plan=structure['plan']
    previous=object_changes.file_origins(plan.get('renamed_paths',{}),structure['files'],plan.get('replaced_paths',()))
    result={key for key in resources['whole'] if key not in context.data['entries']};submitted=structure['files']
    original=structure.get('unprojected_files',{})
    for path,row in resources['files'].items():
        if path not in submitted:continue
        source=previous.get(path,path);raw=(context.frozen/source).read_bytes() if source in context.data['files'] else None
        target=original.get(path,submitted[path]) if path in projected_indexes else submitted[path]
        if not xml_compare.file_equal(path,raw,target):result.update(row['streams'])
    relocated=plan.get('renamed_paths',{})
    for key in resources['whole']:
        if any(relocated.get(path,path) not in submitted for path in context.data['entries'].get(key,{}).get('outputs',())):result.add(key)
    return result


def retargeted_metadata(records,targets,whole,read_source,removed=(),*,identities=None):
    """Recompile whole supplied metadata whose native UUID resolution changes."""
    from crs_tools.metadata import native_identity
    from crs_tools.formats import native_metadata as native
    if identities is None:identities=rebinding_identities(records,targets,removed)
    owners=(set(whole)&records.keys()&targets.keys())-set(removed)
    if not identities or not owners:return {}
    image=read_source(owners);result={}
    for owner in owners:
        found=native_identity.atoms(native.Parser(image[owner].decode('utf-8-sig')).documents())&identities
        if found:result[owner]=sorted(found)
    return result


def complete_stream_retargets(records, targets, files, objects, image, bindings, identities, *, excluded=()):
    """Resolve affected retained streams to complete files in the target tree."""
    if not identities:return {}
    from crs_tools.changes.serialization_context import external_versions

    bound=set(bindings.values())-set(excluded)
    entries={key:dict(owner_id=oid) for oid in records.keys()&targets.keys()
             for key in external_versions(objects[oid][0][11]) if key in bound and key in image}
    affected=retargeted(records,targets,entries,entries,lambda _:image,identities=identities)
    if not affected:return {}
    owners={entries[key]['owner_id'] for key in affected}
    target_routes=routes({oid:targets[oid] for oid in owners})
    result={}
    for key in affected:
        owner=entries[key]['owner_id']
        route=target_routes.get(key)
        if route is None or route['owner_id']!=owner or route['path'] not in files:
            raise ValueError('Missing complete target files for a stream that requires rebinding: '+key)
        paths=tuple(path for path in targets[owner]['files'] if path in files and matches(route,path))
        if route['path'] not in paths:
            raise ValueError('Rebound target resource differs from its declared ownership: '+key)
        result[key]=dict(owner_id=owner,paths=paths)
    return result


def empty_file(route,raw):
    """Recognize explicit empty representations, without changing their bytes."""
    codec=route['codec']
    if codec=='CommandInterface':
        value=xml_compare.file_document(route['path'],raw)
        return (value[0]=='{http://v8.1c.ru/8.3/xcf/extrnprops}CommandInterface'
            and set(value[1])=={'version'} and value[1]['version'] in ('2.20','2.21') and not value[2] and not value[3])
    if codec=='Module' or codec=='Template' and route['path'].endswith('.txt'):
        return raw in (b'',b'\xef\xbb\xbf')
    if codec=='Template' and route['path'].endswith('.bin'):return raw==b''
    namespace={'Help':'http://v8.1c.ru/8.3/xcf/extrnprops','Predefined':'http://v8.1c.ru/8.3/xcf/predef',
        'AdditionalIndexes':'http://v8.1c.ru/8.3/xcf/extrnprops','Aggregates':'http://v8.1c.ru/8.3/xcf/extrnprops'}.get(codec)
    if namespace is None:return False
    from crs_tools.formats import xml_namespaces, xml_qnames
    root,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    allowed={'version'}
    if codec=='Predefined' and root.get(xml_qnames.XSI+'type') is not None:
        if xml_qnames.qname(root.get(xml_qnames.XSI+'type'),xml_namespaces.context(scopes,root))!=(namespace,native_streams.predefined_xml_type(route['kind'])):return False
        allowed.add(xml_qnames.XSI+'type')
    expected={'Help':'Help','Predefined':'PredefinedData','AdditionalIndexes':'AdditionalIndexes',
        'Aggregates':'AccumulationRegisterAggregates'}[codec]
    return (root.tag=='{'+namespace+'}'+expected and not len(root) and not (root.text or '').strip()
        and set(root.attrib)<=allowed and root.get('version') in ('2.20','2.21'))


def source_equal(context,resources,path,raw):
    if path in context.data['files'] and xml_compare.file_equal(path,(context.frozen/path).read_bytes(),raw):return True
    row=resources['files'].get(path)
    if row is None:return False
    from crs_tools.exports import export_coverage
    keys=row['streams']
    if keys and all(key in resources['routes']
            and key not in context.rows[row['owner_id']]['externals'] and path==resources['routes'][key]['path']
            and empty_file(resources['routes'][key],raw) for key in keys):return True
    return all(key in resources['routes'] and resources['routes'][key]['codec']=='Module' and empty_file(resources['routes'][key],raw)
        and (key not in context.rows[row['owner_id']]['externals'] or export_coverage._module(context.image[key])=='') for key in keys)


def clear_intents(resources,files):
    """Empty whole resources may mean removal, never a fabricated native blob."""
    return {key for key,row in resources['routes'].items() if clears_as_removal(row) and row['path'] in files
        and empty_file(row,files[row['path']])}


def clears_as_removal(route):
    return route['codec']=='Help' or route['codec']=='Template' and route['path'].endswith('.bin')


def complete_clears(records,files):
    """Bind whole resources that the complete compiler input should omit."""
    codecs=set()
    if any(name.endswith('/Help.xml') for name in files):codecs.add('Help')
    if any(name.endswith('/Template.bin') and raw==b'' for name,raw in files.items()):codecs.add('Template')
    if not codecs:return {}
    known=routes(records,codecs=codecs)
    result={}
    for key in clear_intents(dict(routes=known),files):
        path=known[key]['path']
        if path in result:raise ValueError('Ambiguous cleared native stream: '+path)
        result[path]=key
    prefixes={str(PurePosixPath(path).with_suffix('')) for path in result if path.endswith('/Help.xml')}
    if prefixes:
        for name in files:
            if any(str(parent) in prefixes for parent in PurePosixPath(name).parents):
                raise ValueError('Page or attachment remains for cleared help: '+name)
    return result


def restore_removed_resources(cleared,expected,rendered,image):
    """Restore a submitted representation only after proving native removal."""
    for path,key in cleared.items():
        if key in image or path in rendered and not xml_compare.file_equal(path,expected[path],rendered[path]):
            raise ValueError('Native resource remains for cleared file: '+path)
    return {path:expected[path] for path in cleared}


def restore_complete_empty_resources(records,expected,rendered,image,*,cleared=None):
    """Prove explicit empty files omitted by the full compiler export."""
    if cleared is None:cleared=complete_clears(records,expected)
    result=restore_removed_resources(cleared,expected,rendered,image)
    supported={'Predefined.xml':'Predefined','Aggregates.xml':'Aggregates',
               'CommandInterface.xml':'CommandInterface','MainSectionCommandInterface.xml':'CommandInterface'}
    absent=expected.keys()-rendered.keys()
    missing={name:supported[leaf] for name in absent
             if (leaf:=name.rsplit('/',1)[-1]) in supported}
    missing.update((name,'ManagedForm') for name in absent if name.endswith('/Ext/Form/Module.bsl')
                   and expected[name] in (b'',b'\xef\xbb\xbf'))
    if not missing:return result
    known=routes(records,codecs=set(missing.values()));bindings={}
    for key,route in known.items():
        path=route['path']
        if route['codec']=='ManagedForm':
            if key not in image or path not in rendered:continue
            path=str(companion_directory(route)/'Module.bsl')
        if missing.get(path)!=route['codec']:continue
        if path in bindings:raise ValueError('Ambiguous empty native resource: '+path)
        bindings[path]=dict(owner_id=route['owner_id'],streams=[key])
    restored,_=normalize_empty_exports(dict(routes=known,files=bindings),
        {name:expected[name] for name in bindings},{},image,records)
    result.update(restored)
    return result


def compilation_files(data,frozen,resources,files,clearing):
    """Deleted payloads are not submitted; real old data may be compiler context."""
    result=dict(files)
    for key in clearing:
        route=resources['routes'][key];path=route['path']
        if route['codec']=='Help':result.pop(path,None);continue
        # Binary template metadata requires a payload in ibcmd bootstrap. Use
        # an existing exported resource solely as context, then discard that
        # native payload. No synthetic bytes or application writer are used.
        previous=data['entries'].get(key,{}).get('outputs',())
        values=[frozen_bytes(frozen,name,data['files'][name]) for name in previous]
        previous_value=next((raw for raw in values if raw),None)
        if previous_value is None:
            from crs_tools.compiler.compiler_report import CompilationRejected
            raise CompilationRejected('ibcmd requires existing nonempty context for empty binary template metadata: '+path)
        result[path]=previous_value
    return result


def normalize_empty_exports(resources,expected,rendered,image,records):
    """Comparison only: prove omitted empty resources by the actual native state."""
    from crs_tools.exports import export_coverage
    from crs_tools.metadata import native_predefined_reader
    from crs_tools.metadata import native_resource_references
    admitted={}
    for path,raw in expected.items():
        if path in rendered and not xml_compare.file_equal(path,raw,rendered[path]):continue
        info=resources['files'].get(path)
        if info is None:continue
        keys=[key for key in info['streams'] if key not in resources.get('retired',{})]
        if not keys:continue
        def empty_target(key):
            route=resources['routes'].get(key)
            if route is None:return False
            if route['codec']=='ManagedForm' and path==str(PurePosixPath(route['path']).with_suffix('')/'Module.bsl'):
                return raw in (b'',b'\xef\xbb\xbf')
            return route['path']==path and empty_file(route,raw)
        if not all(empty_target(key) for key in keys):continue
        def empty(key):
            if key not in image:return True
            content=image[key];codec=resources['routes'][key]['codec']
            if codec=='Module':return export_coverage._module(content)==''
            if codec=='ManagedForm':return not export_coverage._form_module(content)
            if codec=='Template':
                route=resources['routes'][key]
                if route.get('template_type')=='BinaryData':
                    return content in (b'',b'\xef\xbb\xbf{1,\r\n{#base64:}\r\n}')
                return content==b'' or route['path'].endswith('.txt') and content==b'\xef\xbb\xbf'
            if codec=='Predefined':return not native_predefined_reader.read(content,records[info['owner_id']]['kind'])
            if codec=='AdditionalIndexes':
                indexes=set();native_resource_references.additional_indexes(content,index_ids=indexes);return not indexes
            if codec=='Aggregates':return native_resource_references.empty_aggregates(content)
            if codec=='CommandInterface':return export_coverage.empty_command_interface(content)
            if codec=='Help':
                def nonempty(_):raise ValueError('Native Help resource is nonempty: '+key)
                export_coverage._help(content,path,{},nonempty);return True
            return False
        if not all(empty(key) for key in keys):raise ValueError('Native resource is nonempty for an explicitly empty target: '+path)
        admitted[path]=raw
    return dict(rendered,**admitted),sorted(admitted)


def empty_source_files(files,names,image):
    """Represent only actually empty known streams; caller proves the inverse."""
    from crs_tools.exports import export_coverage
    from crs_tools.metadata import native_predefined_reader
    from crs_tools.metadata import native_resource_references
    records=xml_records(files)
    result={};planned=routes(records)
    for name in names:
        route=planned.get(name)
        if route is None or route['path'] in files:continue
        content=image[name];codec=route['codec']
        if codec=='Module' and export_coverage._module(content)=='':result[route['path']]=b'';continue
        if codec=='Template' and route['path'].endswith('.txt') and content in (b'',b'\xef\xbb\xbf'):
            result[route['path']]=content;continue
        if codec not in ('Predefined','AdditionalIndexes','Aggregates','CommandInterface','Help'):continue
        kind=native_streams.family(route['kind'])
        if codec=='Predefined':
            if native_predefined_reader.read(content,kind):continue
        elif codec=='AdditionalIndexes':
            indexes=set();native_resource_references.additional_indexes(content,index_ids=indexes)
            if indexes:continue
        elif codec=='Aggregates':
            if not native_resource_references.empty_aggregates(content):continue
        elif codec=='CommandInterface':
            if not export_coverage.empty_command_interface(content):continue
        elif codec=='Help':
            from crs_tools.formats import native_metadata as native
            if native.render(export_coverage._group(content)) not in ('{5,0}','{5,0,0}'):continue
        version=records[route['owner_id']]['xml_version']
        if version not in ('2.20','2.21'):raise ValueError('Unknown source XML version for empty resource')
        tag={'Predefined':'PredefinedData','AdditionalIndexes':'AdditionalIndexes','Aggregates':'AccumulationRegisterAggregates',
            'CommandInterface':'CommandInterface','Help':'Help'}[codec]
        namespace='http://v8.1c.ru/8.3/xcf/'+('predef' if codec=='Predefined' else 'extrnprops')
        attributes=(' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="'+native_streams.predefined_xml_type(kind)+'"') if codec=='Predefined' else ''
        result[route['path']]=('<'+tag+' xmlns="'+namespace+'"'+attributes+' version="'+version+'"/>').encode('utf-8')
    return result


def _historical_schema_part(original, rebuilt, *, settings, types):
    """Compare only proven positional substitutions on disposable trees."""
    from crs_tools.formats import schema_content as dcs, xml_namespaces, xml_qnames
    # ElementTree discards comments and instructions. Do not infer emptiness in their presence.
    body = original.partition('?>')[2] if original.startswith('<?xml ') else original
    if any(token in body for token in ('<!--', '<?', '<![CDATA[')):
        return False
    source, scopes = xml_namespaces.parse(original)
    target, bindings = xml_namespaces.parse(rebuilt)
    ns = dcs.SETTINGS if settings else dcs.SCHEMA
    q = '{'+ns+'}'
    marker = q+('outputParameters' if settings else 'appearance')
    root = ('Settings',) if settings else ('dataCompositionSchema',)
    if source.get(xml_compare.XML_SPACE) == 'preserve':
        return False
    if not settings:
        source_body, target_body = source[0], target[0]
    else:
        source_body, target_body = source, target
    changed = False
    stack = [(source_body, target_body, root)]
    while stack:
        old, new, path = stack.pop()
        if old.tag != new.tag or old.tag != q+path[-1]:
            return False
        if old.get(xml_compare.XML_SPACE) == 'preserve':
            continue
        if len(old) == len(new)+1:
            nodes = old.findall(marker)
            if len(nodes) != 1 or new.find(marker) is not None:
                return False
            node = nodes[0]
            if (node.attrib or len(node) or node.text is not None or (node.tail or '').strip(' \t\n\r')
                    or any(not child.tag.startswith(q) for child in old)):
                return False
            order = tuple(child.tag[len(q):] for child in old)
            if (path == ('Settings','item')
                    and not _structure_kind(old,scopes,ns,'StructureItemGroup')):
                return False
            if not _legacy_schema_slot(path, order):
                return False
            old.remove(node)
            if not len(old) and not (old.text or '').strip(' \t\n\r'):
                old.text = None
            changed = True
        if len(old) != len(new):
            return False
        for a,b in zip(old,new):
            if a.tag != b.tag:
                if not types or settings or not _match_schema_type(a,b,path,scopes,types):
                    return False
                changed = True
                continue
            child = a.tag.removeprefix(q)
            if not a.tag.startswith(q) or not _schema_child(path,child,old,a,scopes,ns):
                continue
            stack.append((a,b,(*path,child)))
    return changed and xml_compare.canonical(source,scopes) == xml_compare.canonical(target,bindings)


def _match_schema_type(a,b,path,scopes,types):
    from crs_tools.formats import schema_content as dcs, xml_qnames
    if (path[1:] not in (('dataSet','field','valueType'),('calculatedField','valueType'),
                         ('parameter','valueType')) or a.tag != '{'+dcs.CORE+'}Type'
            or b.tag != '{'+dcs.CORE+'}TypeId' or a.attrib or b.attrib or len(a) or len(b) or not a.text):
        return False
    uri, name = xml_qnames.qname(a.text,scopes[a])
    if uri != dcs.CONFIG or not b.text or types.get('cfg:'+name) != b.text:
        return False
    a.tag, a.text = b.tag, b.text
    return True


def _structure_kind(node,scopes,ns,*names):
    from crs_tools.formats import xml_qnames
    value = node.get(xml_qnames.XSI+'type')
    return bool(value and xml_qnames.qname(value,scopes[node]) in {(ns,k) for k in names})


def _schema_child(path,child,parent,node,scopes,ns):
    from crs_tools.formats import xml_qnames
    if path[0] == 'dataCompositionSchema':
        if path == ('dataCompositionSchema','dataSet') and child == 'field':
            return _structure_kind(node,scopes,ns,'DataSetFieldField')
        return (len(path)==1 and child in ('dataSet','calculatedField','parameter')
                or child=='valueType' and path[-1] in ('field','calculatedField','parameter'))
    if path == ('Settings',) and child == 'item':
        return _structure_kind(node,scopes,ns,'StructureItemGroup','StructureItemTable')
    if path == ('Settings','item') and child in ('row','column'):
        return (_structure_kind(parent,scopes,ns,'StructureItemTable')
                and node.get(xml_qnames.XSI+'type') is None)
    if path[:3] == ('Settings','item','row') and child=='item' and len(path)<5:
        return node.get(xml_qnames.XSI+'type') is None
    return (path in (('Settings','item'),('Settings','item','item')) and child == 'item'
            and _structure_kind(parent,scopes,ns,'StructureItemGroup')
            and _structure_kind(node,scopes,ns,'StructureItemGroup'))


def _legacy_schema_slot(path, order):
    """Only sibling positions observed in the original storage format."""
    if path == ('dataCompositionSchema','dataSet','field'):
        if order[:3] != ('dataPath','field','title'):
            return False
        rest = order[3:]
        if rest in (('appearance',),('role','appearance')):
            return True
        if rest[:2] == ('useRestriction','attributeUseRestriction'):
            return rest[2:] in (('role','appearance'),('valueType','appearance'))
        if rest[:1] == ('attributeUseRestriction',):
            rest = rest[1:]
        return rest[:2]==('valueType','appearance') and all(name=='availableValue' for name in rest[2:])
    if path == ('dataCompositionSchema','calculatedField'):
        return (order[:3]==('dataPath','expression','title') and order[-2:]==('appearance','valueType')
                and order[3:-2] in ((),('orderExpression',),('presentationExpression',)))
    if path == ('Settings',):
        return order in (('outputParameters',),('selection','filter','outputParameters','item'),
                         ('selection','order','outputParameters','item'))
    if path == ('Settings','item','column'):
        return order == ('name','order','selection','outputParameters')
    if path[:3] == ('Settings','item','row'):
        row = ('groupItems','order','selection','outputParameters','item')
        return order == {3:row,4:('name',)+row,5:row+('groupState',)}.get(len(path))
    if path == ('Settings','item'):
        group = ('groupItems','order','selection','outputParameters')
        return order in (group[1:], group, group+('item',), group+('item','item'))
    if path == ('Settings','item','item'):
        return order == ('order','selection','outputParameters')
    if path == ('Settings','item','item','item'):
        return order == ('groupItems','order','selection','conditionalAppearance','outputParameters')
    return False


def schema_difference(before, after, *, historical=False, types=None):
    """Return the first mismatching part after validating both containers."""
    from crs_tools.formats import schema_content
    left, right = schema_content.unpack(before), schema_content.unpack(after)
    if len(left) != len(right):
        return 'Settings count'
    for i, (a, b) in enumerate(zip(left, right)):
        if a == b:
            continue
        original, rebuilt = a.decode('utf-8-sig'), b.decode('utf-8-sig')
        if xml_compare.document(original) == xml_compare.document(rebuilt):
            continue
        if historical and i < len(left)-1 and _historical_schema_part(original, rebuilt, settings=i>0, types=types):
            continue
        return 'schema' if i == 0 else 'layout' if i == len(left)-1 else f'Settings[{i}]'
    return None


def source_values_equal(route,before,after,*,require_schema=False,historical=False,types=None):
    """Compare complete source values, including nontext module companions."""
    from crs_tools.formats import native_metadata as native
    if route.get('codec')=='Template' and route.get('template_type')=='DataCompositionSchema':
        difference = schema_difference(before, after, historical=historical, types=types)
        if require_schema and difference:
            raise ValueError('Native DCS differs in '+difference)
        return difference is None
    if require_schema:
        raise ValueError('Expected a DataCompositionSchema template')
    if before==after:return True
    if route['codec']=='Module':
        from crs_tools.exports import export_coverage
        from crs_tools.formats import module_stream
        return (export_coverage._module(before) is not None and export_coverage._module(before)==export_coverage._module(after)
            and module_stream.module_companions(before)==module_stream.module_companions(after))
    if route['codec']=='WSDefinition':
        from crs_tools.exports.export_coverage import ws_definition
        left,old_imports=ws_definition(before)
        right,new_imports=ws_definition(after)
        return old_imports==new_imports and xml_compare.file_equal(route['path'],left,right)
    if route['codec']=='Template' and route['path'].endswith('.txt'):
        return before.decode('utf-8-sig')==after.decode('utf-8-sig')
    if route['codec']=='Template' and route.get('template_type')=='DataCompositionAppearanceTemplate':
        return xml_compare.file_equal(route['path'],before,after)
    if route['codec']=='Template' and route.get('template_type')=='GraphicalSchema':
        left_xml=before.decode('utf-8-sig').lstrip().startswith('<')
        right_xml=after.decode('utf-8-sig').lstrip().startswith('<')
        if left_xml or right_xml:
            return left_xml and right_xml and xml_compare.file_equal(route['path'],before,after)
    if route['codec']=='Aggregates':
        from crs_tools.metadata.native_resource_references import empty_aggregates
        # With no rows, 1C omits the file even if the table retains columns
        # from a previous declaration. Prove emptiness before refilling it.
        if empty_aggregates(before) and empty_aggregates(after):return True
    def value(node):
        if isinstance(node,list):return tuple(value(child) for child in node)
        text=native.val(node)
        if not node.quoted and text.startswith('#base64:'):return ('bytes',base64.b64decode(''.join(text[8:].split()),validate=True))
        return node.quoted,text
    if route['codec']=='HomePageWorkArea':
        from crs_tools.metadata.native_resource_references import home_page_values
        return value(home_page_values(before))==value(home_page_values(after))
    if route['codec']=='Help':
        from crs_tools.exports.export_coverage import _group,help_payload,help_slots

        left,right=_group(before),_group(after)
        pages,attachments=help_slots(left)
        if (pages,attachments)!=help_slots(right):return False
        directory=PurePosixPath(route['path']).with_suffix('')
        for language,slot in pages.items():
            path=str(directory/(language+'.html'))
            if not xml_compare.file_equal(path,help_payload(left[slot]),help_payload(right[slot])):return False
            right[slot]=left[slot]
        return value(left)==value(right)
    def values(raw):
        docs=native.Parser(raw.decode('utf-8-sig')).documents()
        if route['codec']=='Rights':
            from crs_tools.changes.role_rights_native import order_file_objects
            docs=order_file_objects(docs)
        return value(docs)
    return values(before)==values(after)


def verify_compiled_source(files, names, native_image, compiler, platform, work, compilation_inputs):
    """Prove resource values with the same stock inverse for every source."""
    from crs_tools.exports import export_snapshot
    from crs_tools.formats import cf_records
    from crs_tools.ibcmd import Driver

    empty_files = empty_source_files(files, names, native_image)
    source = compilation_inputs(dict(files, **empty_files))
    source.update(empty_files)
    directory = work/'xml'
    export_snapshot.write_files(directory, source, exclusive=True)
    candidate = work/'proof.cf'
    with Driver(compiler, base_free=True) as backend:
        backend.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    inventory, _ = cf_records.record_fingerprints(candidate)
    rebuilt = cf_records.read_records(candidate, set(names) & inventory.keys())
    planned = routes(xml_records(files))
    for name in names:
        route = planned[name]
        if name not in rebuilt:
            if route['codec']=='Help' and route['path'] in empty_files:
                continue
            raise ValueError('Compiler source export loses native resource values: '+name)
        if not source_values_equal(route, native_image[name], rebuilt[name]):
            raise ValueError('Compiler source export loses native resource values: '+name)
    files.update(empty_files)
    return dict(compiled_cf=candidate, source_files=empty_files)


def verify_source(context,key,files,names,*,selection=None,image=None):
    """A discovery warning needs a complete native inverse, not a waiver."""
    from crs_tools.changes import bootstrap_context

    active=getattr(context,'verifying_resources',set())
    if key in active:raise ValueError('Cyclic native resource source verification')
    context.verifying_resources=active;active.add(key)
    try:
        native_image=context.image if image is None else image

        def compilation_inputs(represented):
            selected=selection if selection is not None else bootstrap_context.AddressedSelection(context,{key},represented)
            selected.closure()
            return selected.files()

        compiler=dict(compiler=dict(backend='ibcmd',executable=context.request['executable']),
                      compiler_timeout_seconds=context.request.get('compiler_timeout_seconds'))
        work=context.folder/('resource-proof-'+uuid.uuid4().hex)
        return verify_compiled_source(files,names,native_image,compiler,context.request['platform'],work,compilation_inputs)
    finally:active.remove(key)


def verify_snapshot_source(executable, platform, snapshots, owner, work, files, names, *, timeout=None):
    """Verify a scoped export using only the respective pinned endpoint."""
    from crs_tools.changes import bootstrap_context
    from crs_tools.exports import object_xml_changes

    native_input = object_xml_changes.snapshot_rows(snapshots['snapshots'], owner)

    def compilation_inputs(represented):
        selection = bootstrap_context.SnapshotSelection(executable, platform, snapshots, native_input, owner,
                                                        represented, work)
        selection.closure()
        return selection.files()

    compiler = dict(compiler=dict(backend='ibcmd', executable=str(executable)), compiler_timeout_seconds=timeout)
    return verify_compiled_source(files,names,native_input['image'],compiler,platform,work,compilation_inputs)
