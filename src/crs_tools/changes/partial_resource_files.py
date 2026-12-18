"""Whole compound resources in a sparse basis; no application serialization.

An existing primary Help/Picture/XML-template file authorizes replacing its
companions. Missing files of unchanged resources may be read from the basis.
The compiler's complete inverse export must prove every proposed binding.
"""
from crs_tools.repository.cf_versions import digest
from crs_tools.exports.configuration_inventory import ROOT_RESOURCE_PLAN
from crs_tools.changes.complete_resource_removals import (
    nonroot_module_requests, parse_resource_removal_requests, root_resource_plan,
)
from crs_tools.changes.resource_retargets import resource_retarget_proof, verify_reference_retargets
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file, relative as relative_path
import copy
from pathlib import PurePosixPath

from crs_tools.metadata import metadata_structure, native_streams, native_asset_owners
from crs_tools.changes import object_resources
from crs_tools.changes.opaque_help import opaque_help_routes
from crs_tools.exports.export_snapshot import frozen_declarations
from crs_tools.changes.native_owner_paths import ROOT_OPTIONS, opaque_root_routes, root_resource_routes
from crs_tools.changes.partial_command_interfaces import inline_root_commands
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import partial_form_files
from crs_tools.exports import partial_vendor_support
from crs_tools.repository.repository_metadata import matches_cached_version
from crs_tools.runtime import resource_limits as limits
from xml.etree import ElementTree as ET


def opaque_resource_option(routes,key,name):
    route=routes.get(key)
    if route is None:return None
    if route['path']==name:return route['option']
    if route['option'] in ('bootstrap-root-resource','bootstrap-opaque-help'):
        if object_resources.matches(route,name):return route['option']
    return None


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


class DeclarationPass:
    """Share read-only XML within a single scan, never across scans or review."""
    def __init__(self, data, frozen, working):
        self.data, self.frozen, self.working = data, frozen, working
        self._selection = None

    def read(self, paths):
        # Empty-file filtering, aliases and explicit removals can change the
        # effective selection even within one pass. Keep only the latest set.
        selection = {name:(row['bytes'], row['sha256']) for name,row in paths.items()}
        if selection != self._selection:
            self._source, self._target = declarations(self.data, self.frozen, self.working, paths)
            self._selection = selection
        # Lifecycle and retargeting extend their maps with different owners.
        return self._source.copy(), self._target.copy()


def declarations(data,frozen,working,paths):
    from crs_tools.changes import xml_compare
    definitions={row['definition']['path']:oid for oid,row in data['objects'].items() if row.get('definition')}
    records={};targets={};candidates={}
    for name in paths:
        if name not in definitions and (name in data['files'] or not xml_compare.xml_source_file(name)):continue
        raw=frozen_bytes(working,name,paths[name])
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe partial resource owner XML')
        top=ET.fromstring(raw)
        if top.tag!=partial.Q+'MetaDataObject':
            if name in definitions:raise ValueError('Invalid partial resource owner declaration')
            continue
        if len(top)!=1:raise ValueError('Invalid partial resource owner declaration')
        after=top[0];oid=after.get('uuid');row=data['objects'].get(oid)
        if not row or not row.get('definition'):continue
        definition=row['definition'];old=definition['path'];source=frozen_bytes(frozen,old,data['files'][old])
        before=partial.metadata_xml(source,oid)
        if before.tag!=after.tag:raise ValueError('Partial resource owner cannot change class')
        records[oid]=dict(id=oid,**definition,node=before)
        changed=name!=old or not xml_compare.file_equal(name,source,raw)
        candidates.setdefault(oid,[]).append((changed,dict(definition,id=oid,path=name,node=after)))
    for oid,rows in candidates.items():
        changed=[row for active,row in rows if active]
        if len(changed)>1:raise ValueError('Duplicate partial metadata UUID')
        targets[oid]=changed[0] if changed else rows[0][1]
    implicit = resource_source_declarations(data,frozen,paths,definitions,records)
    records.update(implicit);targets.update(implicit)
    return records,targets


def frozen_predefined_resources(data,frozen,snapshot,declarations,changes,read_source):
    """Yield whole unchanged XML resources that use a changed native value."""
    from crs_tools.changes import predefined_rebinding
    identities=tuple(row['before'].encode('ascii') for row in changes.values())
    for oid,(definition,saved) in declarations.items():
        record=data['objects'][oid]['definition']
        for suffix,route in predefined_rebinding.xml_resource_routes(record['kind']):
            key=oid+suffix
            entry=data['entries'].get(key)
            if not entry or entry['owner_id']!=oid or entry['status']!='supported':
                continue
            name=native_streams.export_path(record,route)
            outputs=set(entry['outputs'])
            if name not in outputs:
                continue
            names=outputs|{definition}
            module=str(PurePosixPath(name).with_suffix('')/'Module.bsl')
            codec=route['codec']
            if (any(data['files'].get(path,{}).get('owner_ids')!=[oid] for path in names)
                    or any(snapshot[path]['sha256']!=data['files'][path]['sha256'] for path in names&snapshot.keys())
                    or codec=='ManagedForm' and module in snapshot and module not in outputs):
                continue
            raw=read_source(key)[1]
            if not any(identity in raw for identity in identities):
                continue
            refs=predefined_rebinding.xml_resource_references(codec,raw,changes)
            if refs:
                files={path:frozen_bytes(frozen,path,data['files'][path]) for path in outputs}
                predefined_rebinding.verify_unchanged_declaration(name,files[name],refs,changes)
                files[definition]=frozen_bytes(frozen,definition,saved)
                yield key,dict(owner_id=oid,path=name,codec=codec),files


def stationary_declarations(data,snapshot,excluded):
    for oid, row in data['objects'].items():
        definition = row['definition']
        if oid in excluded or definition is None:
            continue
        path = definition['path']
        saved = data['files'][path]
        if path not in snapshot or snapshot[path]['sha256'] == saved['sha256']:
            yield oid,path,saved


def frozen_predefined_inputs(data,frozen,working,snapshot,source,platform,removed,*,relocated=()):
    """Supply frozen whole declarations and resources with affected native references."""
    from crs_tools.formats import cf_records
    from crs_tools.metadata import metadata_identifiers
    from crs_tools.metadata import native_predefined_reader
    from crs_tools.runtime import platform_profiles
    from crs_tools.changes import predefined_rebinding
    from crs_tools.changes import xml_compare

    if source is None or platform is None or not platform_profiles.legacy(platform):
        return {},{},{}
    calculation='ChartOfCalculationTypes'
    provider_kinds=native_predefined_reader.FAMILIES
    folders=tuple(metadata_structure.folder(kind)+'/' for kind in provider_kinds)
    paths={name for name,row in snapshot.items() if name.startswith(folders) and name.endswith('/Ext/Predefined.xml')
           and row['sha256']!=data['files'].get(name,{}).get('sha256')}
    if not paths:
        return {},{},{}
    provider_classes={metadata_identifiers.class_id(kind) for kind in provider_kinds}
    owners={oid for name in paths for oid in data['files'].get(name,{}).get('owner_ids',())
            if oid not in removed and data['objects'][oid]['class_id'] in provider_classes}
    providers=frozen_declarations(data,frozen,owners)
    value_files={path:frozen_bytes(working,path,snapshot[path]) for path in paths}
    def read(names):
        return cf_records.read_records(source,names)

    changes=predefined_rebinding.changes(providers,providers,data['entries'],value_files,read)
    if not changes:
        return {},{},{}
    affected=predefined_rebinding.affected_source_resources(changes,data['objects'],data['entries'],
        lambda ids:read(ids).items() if ids else (),read,platform,removed=removed)
    consumers=frozen_declarations(data,frozen,{data['entries'][key]['owner_id'] for key in affected})
    result,routes={},{}
    for key,refs in affected.items():
        entry=data['entries'][key]
        oid=entry['owner_id']
        record=consumers.get(oid)
        if record is None or entry.get('status')!='supported':
            raise ValueError('Affected predefined resource lacks verified XML: '+key)
        route=object_resources.routes({oid:record},codecs={'Predefined'}).get(key)
        if route is None:
            raise ValueError('Affected predefined resource has no verified route: '+key)
        primary=route['path']
        if entry['outputs']!=[primary] or data['files'].get(primary,{}).get('owner_ids')!=[oid]:
            raise ValueError('Affected predefined resource differs from its source binding: '+primary)
        original=frozen_bytes(frozen,primary,data['files'][primary])
        current=frozen_bytes(working,primary,snapshot[primary]) if primary in snapshot else original
        if not xml_compare.file_equal(primary,original,current):
            continue
        if any(changes[ref]['after'] is None for ref in refs):
            if record['kind']==calculation:
                raise ValueError('Predefined calculation resource retains a deleted item: '+primary)
            raise ValueError('Predefined account retains a deleted subkonto name: '+primary)
        definition=record['path']
        result[primary]=oid,original
        result[definition]=oid,frozen_bytes(frozen,definition,data['files'][definition])
        routes[key]=dict(owner_id=oid,path=primary)
    declarations={oid:(path,saved) for oid,path,saved in stationary_declarations(data,snapshot,set(removed)|set(relocated))}
    with cf_records.open_cf_records(source,file_backed=True) as read_body:
        bodies=predefined_rebinding.body_references(((oid,read_body(oid)[1]) for oid in declarations),changes)
        for key,route,files in frozen_predefined_resources(data,frozen,snapshot,declarations,changes,read_body):
            routes[key]=route
            result.update((name,(route['owner_id'],raw)) for name,raw in files.items())
    for oid,refs in bodies.items():
        path,saved=declarations[oid]
        raw=frozen_bytes(frozen,path,saved)
        predefined_rebinding.verify_unchanged_declaration(path,raw,refs,changes)
        result[path]=oid,raw
    return result,routes,bodies


def whole_resource_routes(records):
    routes = object_resources.routes(records)
    assets = {key.partition('.')[0]:dict(kind=route['kind']) for key,route in routes.items()}
    return {key:route for key,route in routes.items() if route['codec']!='ManagedForm'
            and native_streams.bootstrap_route(assets,key) is not None}


def resource_source_declarations(data,frozen,paths,definitions,materialized):
    """Find frozen owners of submitted canonical resource primary files."""
    candidates = set()
    for name in paths.keys()-definitions.keys()-{'ConfigDumpInfo.xml'}:
        if name in data['files']:
            owners = data['files'][name]['owner_ids']
            if len(owners)==1:
                candidates.add(owners[0])
            continue
        for parent in PurePosixPath(name).parents:
            path = 'Configuration.xml' if str(parent)=='.' else str(parent)+'.xml'
            if path in definitions:
                candidates.add(definitions[path])
                break
    explicit = {definitions[path] for path in paths.keys() & definitions.keys()}
    records = frozen_declarations(data,frozen,candidates-materialized.keys()-explicit)
    files = data['files']
    owners = set()
    for route in whole_resource_routes(records).values():
        path,owner = route['path'],route['owner_id']
        if path in paths and (path not in files or files[path]['owner_ids']==[owner]):
            owners.add(owner)
    return {oid:records[oid] for oid in owners}


def _edited_companions(route, outputs, files, snapshot, moves=None):
    """Compare a submitted companion with its own frozen output, even after a rename."""
    if not object_resources.has_companions(route):
        return False
    for source in outputs:
        target = moves[source] if moves is not None else source
        if target in snapshot and source in files and snapshot[target]['sha256'] != files[source]['sha256']:
            object_resources.require_ws_definition((route,), snapshot)
            return True
    return False


def frozen_resource_companions(data,frozen,snapshot,selected,allowed,*,new_routes=(),removed_modules=(),
                               recompiled_declarations=(),known=None):
    """Complete submitted resources and preserve their unedited owner files."""
    files = data['files']
    changed = {name for name,current in snapshot.items() if current['sha256']!=files.get(name,{}).get('sha256')}
    owners = {route['owner_id'] for route in new_routes if route['codec']!='ManagedForm'
              and route['path'] in snapshot and route['owner_id'] in selected
              and (data['objects'][route['owner_id']]['definition'] is not None or route.get('option')=='bootstrap-opaque-help')}
    owners.update(row['owner_id'] for row in removed_modules if row['owner_id'] in selected)
    owners.update(oid for oid in recompiled_declarations if oid in selected)
    for oid in selected:
        definition = data['objects'][oid]['definition']
        if definition and definition['path'] in changed and files[definition['path']]['owner_ids']==[oid]:
            owners.add(oid)
    candidates = set()
    for name in snapshot.keys() & files.keys()-{'ConfigDumpInfo.xml'}:
        file_owners = files[name]['owner_ids']
        if len(file_owners)==1 and file_owners[0] in selected:
            candidates.add(file_owners[0])
    if not (candidates or owners):
        return {}
    completed = set()
    routes = whole_resource_routes(frozen_declarations(data,frozen,candidates,known=known))
    if data.get('root_id') in candidates:
        routes.update(opaque_root_routes(data))
    routes.update(opaque_help_routes(data,candidates))
    for key,route in routes.items():
        name,owner = route['path'],route['owner_id']
        entry = data['entries'].get(key)
        if (not entry or entry['owner_id']!=owner or entry.get('status')!='supported'
                or name not in entry['outputs'] or name not in files or files[name]['owner_ids']!=[owner]):
            continue
        outputs = entry['outputs']
        if name in snapshot:
            owners.add(owner)
        elif _edited_companions(route, outputs, files, snapshot) and all(
                path in allowed and path in files and files[path]['owner_ids']==[owner]
                and object_resources.matches(route,path) for path in outputs):
            owners.add(owner)
            completed.add(key)
    result = {}
    protected = data.get('vendor_support',{})
    for key,entry in data['entries'].items():
        owner,names = entry['owner_id'],entry['outputs']
        if (owner not in owners or entry.get('status')!='supported'
                or key not in completed and changed.intersection(names)):
            continue
        for name in names:
            if name in allowed and name not in snapshot and name not in protected and files[name]['owner_ids']==[owner]:
                result[name] = owner,frozen_bytes(frozen,name,files[name])
    return result


def frozen_moved_resources(data, frozen, snapshot, selected, lifecycle):
    """Complete known outputs through same-format moves, respecting whole primary edits."""
    routes = lifecycle['resources']
    prior, target = routes['prior_routes'], routes['routes']
    moves = lifecycle['renamed_paths']
    submitted = {}
    for path, binding in routes['files'].items():
        for key in binding['target_streams']:
            submitted.setdefault(key, set()).add(path)
    excluded = routes['whole'] | lifecycle['clearing'] | routes['replacements'].keys()
    files = data['files']
    result = {}
    for key in (prior.keys() & target.keys() & data['entries'].keys()) - excluded:
        before, after = prior[key], target[key]
        entry = data['entries'][key]
        owner = entry['owner_id']
        outputs = entry['outputs']
        if (owner not in selected or owner != before['owner_id'] or owner != after['owner_id']
                or before['codec'] == 'ManagedForm' or entry.get('status') != 'supported'
                or before['path'] not in outputs or moves.get(before['path']) != after['path']):
            continue
        if not all(name in moves and name in files and files[name]['owner_ids'] == [owner]
                   and object_resources.matches(before, name) and object_resources.matches(after, moves[name])
                   for name in outputs):
            continue
        if key in submitted:
            if not submitted[key] <= {moves[name] for name in outputs}:
                raise ValueError('New companion requires its whole primary: '+after['path'])
            if not _edited_companions(after, outputs, files, snapshot, moves):
                continue
        for name in outputs:
            if moves[name] in snapshot:
                frozen_file(frozen, name, files[name])
            else:
                result[moves[name]] = owner, frozen_bytes(frozen, name, files[name])
    return result


def empty_new_files(data,frozen,working,paths,*,source=None,platform=None,declaration_pass=None):
    """A new empty optional file without a native row changes no configuration."""
    names=set(paths)-data['files'].keys()
    if not names:return set()
    records,targets=(declaration_pass or DeclarationPass(data,frozen,working)).read(paths)
    resources=object_resources.plan_records(records,targets,paths);assets=native_asset_owners.asset_owners(targets);ignored=set()

    def ignore_empty(route):
        name=route['path']
        if any(path!=name and object_resources.matches(route,path) for path in paths):
            raise ValueError('Empty resource has supplied companion files: '+name)
        ignored.add(name)

    if source is not None:
        from crs_tools.changes import opaque_help
        from crs_tools.changes import opaque_indexes
        from crs_tools.changes import opaque_templates
        from crs_tools.changes import partial_command_interfaces

        empty_binary={name for name in names if name.endswith('/Ext/Template.bin') and paths[name]['bytes']==0}
        ignored.update(opaque_templates.vacant_binary_routes(data,source,platform,empty_binary))
        empty_indexes={name for name in names if name.endswith(opaque_indexes.SUFFIX)
            and object_resources.empty_file(dict(path=name,codec='AdditionalIndexes'),frozen_bytes(working,name,paths[name]))}
        ignored.update(opaque_indexes.empty_unrepresented_paths(data,source,platform,empty_indexes))
        empty_help={name for name in names if opaque_help.is_help_path(name)
            and object_resources.empty_file(dict(path=name,codec='Help'),frozen_bytes(working,name,paths[name]))}
        for route in opaque_help.new_routes(data,empty_help,source,platform).values():
            ignore_empty(route)
        empty_interfaces={name for name in names if name.endswith(partial_command_interfaces.OWNED_SUFFIX)
            and object_resources.empty_file(dict(path=name,codec='CommandInterface'),frozen_bytes(working,name,paths[name]))}
        ignored.update(route['path'] for key,route in partial_command_interfaces.opaque_registered_routes(
            data,empty_interfaces,source,platform).items() if key not in data['entries'])
    candidates,occupied=root_resource_candidates(data,paths)
    for suffix,route in candidates.items():
        name=route['path']
        if suffix in occupied or route['codec'] not in ('Module','Help'):continue
        if route['codec']=='Module' and paths[name]['bytes'] not in (0,3):continue
        if object_resources.empty_file(route,frozen_bytes(working,name,paths[name])):
            ignore_empty(route)
    for key in resources['whole']-data['entries'].keys():
        route=resources['routes'][key];name=route['path']
        if name not in names or native_streams.bootstrap_route(assets,key) is None:continue
        if route['codec'] not in ('Module','Help','Predefined','AdditionalIndexes','Aggregates','CommandInterface','Template'):continue
        raw=frozen_bytes(working,name,paths[name])
        if object_resources.empty_file(route,raw):
            ignore_empty(route)
    return ignored


def scan_inputs(data,frozen,working):
    protected={name:data['files'][name] for name in data.get('vendor_support',{})}
    return partial_vendor_support.editable_snapshot(data,partial.scan(working,vendor_files=protected),working,frozen=frozen)


def scan_working(data,frozen,working,*,include_root_plan=False,source=None,platform=None):
    from crs_tools.changes.root_registration_edits import PLAN_FILE
    paths=scan_inputs(data,frozen,working);ignored=empty_new_files(data,frozen,working,paths,source=source,platform=platform)
    ignored.add(PLAN_FILE)
    if not include_root_plan:ignored.add(ROOT_RESOURCE_PLAN)
    return {name:row for name,row in paths.items() if name not in ignored}


def retargeted_owners(data,frozen,working,paths,structure,source,platform,*,declaration_pass=None):
    """Select materialized owners whose readable metadata/resource links change UUID."""
    from crs_tools.formats import cf_records
    from crs_tools.changes import xml_compare
    records,targets=(declaration_pass or DeclarationPass(data,frozen,working)).read(paths)
    removed=set(structure['plan']['removed_ids']) if structure else set()
    opaque=set(structure['plan'].get('opaque_root_removal_ids',())) if structure else set()
    removed_streams=structure['plan'].get('resource_lifecycle',{}).get('removed_streams',{}) if structure else {}
    if structure:targets.update(structure['records'])
    missing=removed-records.keys()-opaque
    files={data['objects'][oid]['definition']['path']:frozen_bytes(frozen,
        data['objects'][oid]['definition']['path'],data['files'][data['objects'][oid]['definition']['path']]) for oid in missing}
    records.update(object_resources.xml_records(files))
    resources=object_resources.plan_records(records,targets,paths,entries=data['entries'])
    def read(names):
        if source is None:raise ValueError('Resource reference selection requires the original CF')
        return cf_records.read_records(source,names)
    retired_ids=set(removed)
    if opaque:
        from crs_tools.changes.opaque_root_removals import prove
        retired_ids.update(value for row in prove(data,read(opaque),opaque,platform).values() for value in row['generated'])
    whole={key for key in resources['whole'] if data['entries'].get(key,{}).get('owner_id') not in removed}
    retired=object_resources.retired_identities(records,targets,retired_ids)
    identities=retired|object_resources.rebound_identities(records,targets)
    streams=object_resources.retargeted(records,targets,data['entries'],whole,read,identities=identities)
    unchanged=set()
    if identities:
        for oid in records.keys()&targets.keys()-removed:
            before=records[oid]['path'];after=targets[oid]['path']
            if before==after and (after not in paths or xml_compare.file_equal(after,
                    frozen_bytes(frozen,before,data['files'][before]),frozen_bytes(working,after,paths[after]))):
                unchanged.add(oid)
    bodies=object_resources.retargeted_metadata(records,targets,unchanged,read,identities=identities)
    from crs_tools.changes import predefined_rebinding
    value_files={}
    for key in resources['whole'] & data['entries'].keys():
        route=resources['routes'][key];name=route['path']
        if route['codec']!='Predefined':continue
        raw=frozen_bytes(working,name,paths[name])
        if name in data['files'] and xml_compare.file_equal(name,frozen_bytes(frozen,name,data['files'][name]),raw):continue
        value_files[name]=raw
    if value_files:
        for key in resources['whole'] & data['entries'].keys():
            route=resources['routes'][key];name=route['path']
            if name.endswith('.xml') and route['codec'] not in ('Predefined','Help','Picture'):
                value_files[name]=frozen_bytes(working,name,paths[name])
    values=predefined_rebinding.proof(records,targets,data['entries'],value_files,records.keys()-removed,read)
    root_retargets={}
    if identities and structure:
        routes=opaque_root_routes(data)
        candidates={key for key,route in routes.items() if key not in removed_streams and route['path'] in paths
                    and native_streams.route_role(route) in native_streams.STRUCTURED_ROLES}
        if candidates:
            root_retargets={key:sorted(refs&identities) for key,refs in opaque_root_references(data,read,candidates,platform).items()
                            if refs&identities}
    owners=({data['entries'][key]['owner_id'] for key in streams}|bodies.keys()
        |values.get('bodies',{}).keys()|{data['entries'][key]['owner_id'] for key in values.get('streams',{})}
        |{row['owner_id'] for row in values.get('changes',{}).values()})
    return owners,root_retargets


def opaque_exchange_content(data,paths,source,platform):
    from crs_tools.changes.native_owner_paths import retained_resource_routes

    return retained_resource_routes(data,paths,source,platform,kind='ExchangePlan',codec='ExchangePlanContent')


def edited_exchange_content(data,frozen,working,snapshot,source,platform):
    from crs_tools.changes import xml_compare

    paths={name for name,row in snapshot.items() if name in data['files']
           and row['sha256']!=data['files'][name]['sha256']}
    routes=opaque_exchange_content(data,paths,source,platform)
    return {key:row for key,row in routes.items() if not xml_compare.file_equal(row['path'],
            frozen_bytes(frozen,row['path'],data['files'][row['path']]),
            frozen_bytes(working,row['path'],snapshot[row['path']]))}


TEMPLATE_RETARGET_ROLES={'DataCompositionSchema':('6','dcs-schema'),
                         'DataCompositionAppearanceTemplate':('7','appearance-template'),
                         'GraphicalSchema':('8','graphical-template')}


def stationary_reference_retargets(data,frozen,snapshot,source,platform,replacements,excluded,excluded_streams):
    """Select whole frozen assets with the same named link and a matching native UUID."""
    from crs_tools.formats import cf_records
    from crs_tools.changes.metadata_type_references import UUID_BYTES
    from crs_tools.changes.external_dependencies import DIRECT_RESOURCE_ROLES
    from crs_tools.changes import partial_command_interfaces
    from crs_tools.changes import partial_role_rights

    retired = {oid.encode('ascii') for oid in replacements}
    roles = DIRECT_RESOURCE_ROLES
    codecs = {codec for codec,role in native_streams.CODEC_ROLES.items() if role in roles}
    qualified_names = {name for _,name in replacements.values()}
    if any(name.startswith('StyleItem.') for name in qualified_names):
        template_roles = TEMPLATE_RETARGET_ROLES
    elif any(name.startswith('BusinessProcess.') for name in qualified_names):
        template_roles = {'GraphicalSchema':TEMPLATE_RETARGET_ROLES['GraphicalSchema']}
    else:
        template_roles = {}
    if template_roles:codecs.add('Template')
    native_root_routes = opaque_root_routes(data)
    opaque_interfaces = partial_command_interfaces.opaque_routes(data,data['files'].keys(),source,platform)
    opaque_rights = partial_role_rights.opaque_routes(data,data['files'].keys(),source,platform)
    opaque_exchange = opaque_exchange_content(data,data['files'].keys(),source,platform)
    opaque_routes = native_root_routes|opaque_interfaces|opaque_rights|opaque_exchange
    proofs,files,owner_routes,interface_candidates,rights_candidates = {},{},{},{},{}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for key,entry in data['entries'].items():
            oid = entry['owner_id']
            prefix,dot,suffix = key.partition('.')
            outputs = entry['outputs']
            if (not dot or oid is None or oid in excluded or key in excluded_streams or entry['status'] != 'supported'
                    or not any(name.endswith('.xml') for name in outputs)):
                continue
            definition = data['objects'][oid]['definition']
            if definition is None and key not in opaque_routes:
                continue
            if definition is not None and prefix == oid:
                kind = definition['kind']
                rule = native_streams.routes(kind).get('.'+suffix)
                if rule is None or rule['codec'] not in codecs:
                    continue
            names = set(outputs)
            if definition is not None:
                names.add(definition['path'])
            if any(path not in data['files'] or data['files'][path]['owner_ids'] != [oid]
                   or path in snapshot and snapshot[path]['sha256'] != data['files'][path]['sha256']
                   for path in names):
                continue
            template = definition is not None and prefix == oid and rule['codec']=='Template'
            if not template:
                native = read(key)[1]
                if not any(match[0].lower() in retired for match in UUID_BYTES.finditer(native)):
                    continue
            if definition is None:
                route = opaque_routes[key]
            else:
                if oid not in owner_routes:
                    name = definition['path']
                    node = partial.metadata_xml(frozen_bytes(frozen,name,data['files'][name]),oid)
                    owner_routes[oid] = object_resources.routes({oid:dict(id=oid,**definition,node=node)},codecs=codecs)
                route = owner_routes[oid].get(key)
            if route is None or route['path'] not in outputs:
                continue
            role = native_streams.CODEC_ROLES.get(route['codec'])
            if template and route.get('template_type') in template_roles:
                code,role = template_roles[route['template_type']]

                def read_native():
                    if native_streams.template_content_code(definition['kind'],read(oid)[1])!=code:
                        raise ValueError('Frozen template type differs from its native definition: '+oid)
                    return read(key)[1]

            elif role not in roles:
                continue
            else:
                read_native = lambda: native
            path = route['path']
            raw = frozen_bytes(frozen,path,data['files'][path])
            proof = resource_retarget_proof(role,path,raw,replacements,read_native)
            if proof:
                proofs[key] = dict(proof,owner_id=oid)
                files[path] = oid,raw
                if key in opaque_interfaces:
                    interface_candidates[key] = route,raw,raw
                if key in opaque_rights:
                    rights_candidates[key] = route,raw,raw
                files.update((item,(oid,frozen_bytes(frozen,item,data['files'][item])))
                             for item in names-{path})
    interfaces = partial_command_interfaces.prove_routes(data,source,platform,interface_candidates)
    rights = partial_role_rights.prove_routes(data,source,platform,rights_candidates)
    return proofs,files,interfaces,rights,{key:opaque_exchange[key] for key in proofs.keys()&opaque_exchange.keys()}


def unchanged_appearance_retargets(records,targets,files,stream_owners,before,after,removed,added):
    """Find descriptor dependencies that change while the native stream stays equal."""
    new_styles = {row['name']:oid for oid in added if (row:=targets[oid])['kind']=='StyleItem'}
    styles = {oid:(new_styles[row['name']],'StyleItem.'+row['name'])
              for oid in removed & records.keys() if (row:=records[oid])['kind']=='StyleItem'
              and row['name'] in new_styles}
    if not styles:return {}
    result = {}
    for key,oid in stream_owners.items():
        record = targets.get(oid)
        if record is None or record['kind'] not in ('CommonTemplate','Template'):
            continue
        route = object_resources.routes({oid:record},codecs={'Template'}).get(key)
        if (route is None or route['template_type']!='DataCompositionAppearanceTemplate'
                or key not in before or before[key]!=after.get(key)):
            continue
        if any(native_streams.template_content_code(record['kind'],image[oid])!='7' for image in (before,after)):
            raise ValueError('Compiled appearance resource has a different native template type: '+key)
        path = route['path']
        proof = resource_retarget_proof('appearance-template',path,files[path],styles,lambda:before[key])
        if proof:
            verify_reference_retargets({key:proof},before,after)
            result[oid] = proof['references']
    return result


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
    from crs_tools.formats import cf_records
    from crs_tools.metadata import native_configuration_reader as reader
    from crs_tools.formats import native_metadata

    candidates,occupied=root_resource_candidates(data,paths)
    if not candidates:return {}
    if candidates.keys()&occupied:
        names=[candidates[suffix]['path'] for suffix in sorted(candidates.keys()&occupied)]
        raise ValueError('Canonical root resource slot already has a native stream: '+', '.join(names))
    if source is None:raise ValueError('New root resource requires its source CF')
    root=data['root_id'];raw=cf_records.read_records(source,{root})[root]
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


def resource_removal_requests(paths,working):
    """Read the versioned removal document before resolving native owners."""
    if ROOT_RESOURCE_PLAN not in paths:return None,{}
    raw=frozen_bytes(working,ROOT_RESOURCE_PLAN,paths[ROOT_RESOURCE_PLAN])
    if digest(raw)!=paths[ROOT_RESOURCE_PLAN]['sha256']:
        raise ValueError('Resource removal plan changed while reading')
    return raw,parse_resource_removal_requests(raw)


def root_resource_requests(paths,working):
    raw,requested=resource_removal_requests(paths,working)
    return root_resource_plan(raw,requested)


def standalone_module_removals(data,paths,requested,source,platform):
    """Bind canonical removals to native registrations and frozen versions."""
    if not requested:return {}
    from crs_tools.formats import cf_records
    from crs_tools.metadata import native_commands
    from crs_tools.formats import native_metadata as native
    from crs_tools.metadata import native_object_profiles
    from crs_tools.changes import native_owner_paths

    if source is None:raise ValueError('Module removal requires the source CF')
    selections={path:native_streams.module_source_path(path) for path in requested}
    declarations={record[0] for record in selections.values()}
    objects=data['objects']
    folders={tuple(name.split('/')[:-1:2]) for name in declarations}
    owner_folders={path[-1] for path in folders if path}
    classes={cls for (_,cls),kind in native_owner_paths.stored_kinds().items()
             if metadata_structure.folder(kind) in owner_folders}
    chains=[]
    for oid,row in objects.items():
        definition=row['definition']
        if definition is not None and definition['path'] not in declarations:continue
        if definition is None and row['class_id'] not in classes:continue
        chain=native_owner_paths.owner_chain(data,oid)
        if tuple(metadata_structure.folder(kind) for _,kind,_ in chain) in folders:chains.append(chain)
    with cf_records.open_cf_records(source,file_backed=True) as read:
        owners={}
        for oid,kind,_,name in native_owner_paths.declarations(data,read,platform,chains,declarations,label='Module'):
            if owners.setdefault(name,(oid,kind))!=(oid,kind):
                raise ValueError('Ambiguous native module owner: '+name)
        if declarations-owners.keys():raise ValueError('Unknown module owner path: '+min(declarations-owners.keys()))
        command_slots={};removed={};seen=set()
        for path,(declaration,relative,command) in sorted(selections.items()):
            oid,kind=owners[declaration]
            if relative==native_streams.FORM_MODULE_SUFFIX.lstrip('/'):
                raise ValueError('Embedded form module shares its layout stream: '+path)
            if command is None:
                key=oid+native_streams.module_route(kind,relative)['suffix']
            else:
                if oid not in command_slots:
                    body=native.Parser(read(oid)[1].decode('utf-8-sig')).documents()[0]
                    layout=native_object_profiles.layout(kind,platform)
                    command_slots[oid]=native_commands.named_module_streams(body,layout)
                key=command_slots[oid].get(command)
                if key is None:raise ValueError('Unknown native inline command: '+path)
            if key in seen:raise ValueError('Multiple files identify the same native module stream')
            seen.add(key)
            route=dict(owner_id=oid,kind=kind,codec='Module',path=path,
                       reason='explicit-module-removal')
            entry=data['entries'].get(key)
            outputs=set(entry['outputs']) if entry else set()
            if entry is not None:
                if entry['owner_id']!=oid or key not in objects[oid]['entries']:
                    raise ValueError('Module stream does not belong to its native owner: '+path)
                if not matches_cached_version(entry['version'],requested[path]):
                    raise ValueError('Module stream version changed since removal was requested: '+path)
                if any(data['files'][name]['owner_ids']!=[oid] for name in outputs):
                    raise ValueError('Module stream has shared file ownership: '+path)
            companions={path,str(PurePosixPath(path).with_suffix('.bin'))}
            supplied=(outputs|companions)&paths.keys()
            if any(name not in outputs or paths[name]['sha256']!=data['files'][name]['sha256'] for name in supplied):
                raise ValueError('Module removal has competing local changes: '+path)
            if entry is not None:removed[key]=route
    return removed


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
        if not matches_cached_version(entry['version'],version):raise ValueError('Root resource version changed since removal was requested: '+name)
        outputs=set(entry['outputs'])
        if any(data['files'][path]['owner_ids']!=[root] for path in outputs):
            raise ValueError('Root resource has shared file ownership: '+name)
        if any(paths[path]['sha256']!=data['files'][path]['sha256'] for path in outputs&paths.keys()) or any(
                path not in outputs and object_resources.matches(route,path) for path in paths):
            raise ValueError('Root resource has competing local changes: '+name)
        removed[key]=dict(route,reason='explicit-root-resource')
    return raw,removed


def root_control_paths(review):
    from crs_tools.changes.root_registration_edits import PLAN_FILE, has_edits
    return ({PLAN_FILE} if has_edits(review) else set()) | (
        {ROOT_RESOURCE_PLAN} if review.get('root_resource_removals') or review.get('module_removals') else set())


def verify_new_root_modules(routes,records,files):
    """Check full module text and the stock container companions."""
    from crs_tools.exports import export_coverage
    from crs_tools.formats import module_stream
    from crs_tools.changes import xml_compare

    for key,route in routes.items():
        raw=records[key];text=export_coverage._module(raw)
        if (text is None or not module_stream.default_module_companions(module_stream.module_companions(raw))
                or not xml_compare.file_equal(route['path'],files[route['path']],text.encode('utf-8'))):
            raise ValueError('New root module differs from the whole BSL or has nonstandard companions: '+key)


def lifecycle(data,frozen,working,paths,*,root_additions=None,root_removals=None,module_removals=None,new_help=None,interface_additions=None,
              inherited_children=(),declaration_pass=None):
    """Infer explicit additions/clears, independently of bootstrap defaults."""
    records,targets=(declaration_pass or DeclarationPass(data,frozen,working)).read(paths)
    for before, after in inherited_children:
        oid = before['id']
        if oid in targets or oid != after['id']:
            raise ValueError('Conflicting inherited resource declaration: '+after['path'])
        records[oid], targets[oid] = before, after
    resources=object_resources.plan_records(records,targets,paths,entries=data['entries']);assets=native_asset_owners.asset_owners(targets)
    supported={key for key in resources['whole'] if native_streams.bootstrap_route(assets,key) is not None}
    clear_help={key:route for key,route in opaque_help_routes(data).items()
        if route['path'] in paths and object_resources.empty_file(route,frozen_bytes(working,route['path'],paths[route['path']]))}
    root_additions=root_additions or {};new_help=new_help or {};interface_additions=interface_additions or {}
    for key,route in {**root_additions,**new_help,**clear_help,**interface_additions}.items():
        resources['routes'][key]=route
        resources['whole'].add(key)
        for name in paths:
            if not object_resources.matches(route,name):continue
            existing=data['files'].get(name)
            may_replace=key in clear_help or (key in new_help and name==route['path'])
            if name in resources['files'] or existing and (not may_replace or existing['owner_ids']!=[route['owner_id']]):
                label='New root resource' if key in root_additions else 'Command interface' if key in interface_additions else 'Help resource'
                raise ValueError(label+' file has an existing owner: '+name)
            resources['files'][name]=dict(owner_id=route['owner_id'],streams=[key],target_streams=[key])
        supported.add(key)
    raw={resources['routes'][key]['path']:frozen_bytes(working,resources['routes'][key]['path'],paths[resources['routes'][key]['path']])
         for key in supported if object_resources.clears_as_removal(resources['routes'][key])}
    clearing=object_resources.clear_intents(resources,raw)&supported
    module_removals=module_removals or {}
    if competing:=resources['requested']&module_removals.keys():
        raise ValueError('Module removal has competing local changes: '+module_removals[min(competing)]['path'])
    resources['retired'].update(module_removals)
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


def source_documents(data,frozen,cf,keys,*,target_routes=None):
    from crs_tools.formats import cf_records
    from crs_tools.exports import projected_index_export
    owners={data['entries'][key]['owner_id'] for key in keys};files={}
    for oid in owners:
        definition=data['objects'][oid]['definition']
        if definition is None:raise ValueError('Unrepresented resource owner has no source declaration: '+oid)
        name=definition['path'];files[name]=frozen_bytes(frozen,name,data['files'][name])
    records=object_resources.xml_records(files)
    planned=object_resources.routes(records)
    image=cf_records.read_records(cf,keys)
    candidate_indexes=[planned[key] for key in keys if key in planned and planned[key]['codec']=='AdditionalIndexes'
                       and planned[key]['kind'] in projected_index_export.ROUTES]
    index_routes=projected_index_export.workspace_routes(
        data,{route['owner_id'] for route in candidate_indexes},{route['path'] for route in candidate_indexes})
    direct={key:route for key,route in index_routes.items() if key in keys
        and data['entries'][key]['status']=='opaque' and not data['entries'][key]['outputs']}
    representations=object_resources.empty_source_files(files,keys-direct.keys(),image)
    if direct:
        bodies=cf_records.read_records(cf,{route['owner_id'] for route in direct.values()})
        for key,route in direct.items():
            oid=route['owner_id']
            representations[route['path']]=projected_index_export.render(
                route,bodies[oid],image[key],records[oid]['xml_version'])
    unavailable={}
    for key in sorted(keys):
        route=planned.get(key,{})
        name=route.get('path')
        if name in representations:continue
        entry=data['entries'][key]
        proof=object_resources.calculation_source_proof(route,key,entry['version'],image[key]) if entry['status']=='opaque' and not entry['outputs'] else None
        if proof is None:
            raise ValueError('Unrepresented resource is not a proven empty source; materialize a complete source export')
        target=(target_routes or {}).get(key,route)['path']
        if target!=name:proof['source_path']=name
        unavailable[target]=proof
    return files,representations,image,planned,unavailable,set(direct)


def source_manifest(image,representations):
    return dict(source_records={key:digest(raw) for key,raw in sorted(image.items())},
        source_files={name:dict(bytes=len(raw),sha256=digest(raw)) for name,raw in sorted(representations.items())})


def prove_sources(request,data,frozen,cf,keys,work,*,target_routes=None):
    from types import SimpleNamespace
    from crs_tools.changes import bootstrap_context
    files,representations,image,planned,unavailable,direct=source_documents(data,frozen,cf,keys,target_routes=target_routes)
    represented={key:representations[planned[key]['path']] for key in keys if planned[key]['path'] in representations}
    descriptor=source_manifest(image,representations);path=None
    rebuild=represented.keys()-direct
    if rebuild:
        owners=sorted({planned[key]['owner_id'] for key in rebuild})
        selection=bootstrap_context.Selection(data,frozen,set(),{planned[key]['path']:represented[key] for key in rebuild})
        for oid in owners:selection.include(oid,'unrepresented resource source')
        context=SimpleNamespace(request=request,folder=work,image=image)
        proof=object_resources.verify_source(context,owners[0],files,rebuild,selection=selection)
        path=proof['compiled_cf'];descriptor['cf_sha256']=limits.file_digest(path)
    return descriptor,path,represented,unavailable


def validate_source_proof(review,data,frozen,cf,directory):
    from crs_tools.formats import cf_records
    routes=review.get('resource_lifecycle',{}).get('source_streams',{})
    keys=set(routes)
    if not keys:
        if 'source_proof' in review or 'unavailable_source_xml' in review:raise ValueError('Unexpected unrepresented source proof')
        return
    _,representations,image,planned,unavailable,direct=source_documents(data,frozen,cf,keys,target_routes=routes)
    proof=review.get('source_proof');path=directory/'source-proof.cf'
    expected=source_manifest(image,representations)
    rebuild={key for key in keys-direct if planned[key]['path'] in representations}
    if rebuild and not path.is_symlink() and path.is_file():expected['cf_sha256']=limits.file_digest(path)
    if (proof!=expected or review.get('unavailable_source_xml',{})!=unavailable
            or bool(rebuild)!=('cf_sha256' in expected)
            or not rebuild and (path.exists() or path.is_symlink())):
        raise ValueError('Unrepresented source proof differs from current native source')
    if not rebuild:return
    inventory,_=cf_records.record_fingerprints(path);rebuilt=cf_records.read_records(path,rebuild&inventory.keys())
    for key in rebuild:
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
    from crs_tools.formats import cf_records
    records={}
    for oid in selected:
        definition=data['objects'][oid]['definition']
        if definition is None:continue
        raw=expected.get(definition['path'])
        if raw is None:continue
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe empty resource owner XML')
        top=ET.fromstring(raw)
        if top.tag!=partial.Q+'MetaDataObject' or len(top)!=1 or top[0].get('uuid')!=oid:raise ValueError('Invalid empty resource owner declaration')
        records[oid]=dict(id=oid,**definition,node=top[0])
    routes={**object_resources.routes(records),**(root_routes or {})};bindings={};needed=set()
    for key,route in routes.items():
        name=route['path']
        if name not in missing or not object_resources.empty_file(route,expected[name]):continue
        if name in bindings:raise ValueError('Ambiguous empty resource stream: '+name)
        bindings[name]=dict(owner_id=route['owner_id'],streams=[key])
        if key in entries:needed.add(key)
    if not bindings:return set()
    image=cf_records.read_records(cf,needed) if needed else {}
    _,admitted=object_resources.normalize_empty_exports(dict(routes=routes,files=bindings),
        {name:expected[name] for name in bindings},{},image,records)
    if proofs is not None:
        for name in admitted:
            for key in bindings[name]['streams']:proofs.setdefault(key,set()).add(name)
    return set(admitted)


def retained_root_resources(data,frozen,expected,source,platform,affected,excluded):
    """Prove unchanged whole root resources without requiring their declarations."""
    from crs_tools.formats import cf_records
    from crs_tools.metadata import native_resource_references
    from crs_tools.changes import xml_compare
    candidates={}
    for key,route in root_resource_routes(data).items():
        role=native_streams.route_role(route);name=route['path']
        if (key in excluded or role not in ('home-page','command-interface') or name not in expected
                or data['entries'][key]['outputs']!=[name]):continue
        original=frozen_bytes(frozen,name,data['files'][name])
        if xml_compare.file_equal(name,original,expected[name]):candidates[key]=(role,name)
    if not candidates:return {}
    result={}
    known=data['objects'].keys()
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for key,(role,name) in candidates.items():
            raw=read(key)[1]
            links=native_resource_references.unaffected_references(role,raw,known,affected)
            bindings={}
            if links is None and role=='command-interface':
                try:other,commands=native_resource_references.command_interface_references(raw)
                except (ValueError,IndexError,UnicodeError):continue
                links=other|commands;inline=commands-known
                if links&affected or not other<=known:continue
                try:bindings=inline_root_commands(data,read,platform,expected[name],inline,affected,expected)
                except (ValueError,IndexError,UnicodeError):continue
                if inline!=bindings.keys():continue
            if links is not None:
                result[key]=dict(path=name,role=role,sha256=digest(raw),
                                 version=data['entries'][key]['version'],references=sorted(links))
                if bindings:result[key]['inline_commands']=bindings
    return result


def verify_retained_root_resources(proofs,read,versions,platform):
    """Recheck immutable payload bytes, native links and their registered versions."""
    from crs_tools.metadata import native_resource_references

    for key,raw in read(proofs.keys()).items():
        proof=proofs[key]
        if (versions.get(key)!=proof['version'] or digest(raw)!=proof['sha256']
                or sorted(native_resource_references.references(proof['role'],raw))!=proof['references']):
            raise ValueError('Retained root resource bytes, version or references changed: '+key)
    bindings={}
    for proof in proofs.values():
        for value,row in proof.get('inline_commands',{}).items():
            if bindings.setdefault(value,row)!=row:
                raise ValueError('Conflicting retained root interface inline command owner: '+value)
    if not bindings:return
    from crs_tools.metadata import native_identity
    from crs_tools.metadata import native_commands
    from crs_tools.formats import native_metadata as native
    from crs_tools.metadata import native_object_profiles as profiles

    bodies=read({row['owner_id'] for row in bindings.values()});names={}
    for value,row in bindings.items():
        owner=row['owner_id']
        if owner not in names:
            body=native.Parser(bodies[owner].decode('utf-8-sig')).documents()
            native_identity.common_identity(body,owner,row['owner_name'])
            names[owner]=native_commands.names(body[0],profiles.layout(row['kind'],platform))
        if names[owner].get(value)!=row['name']:
            raise ValueError('Retained root interface inline command identity changed: '+value)


def needs_standalone_plan(data,frozen,working,paths):
    """Use the common resource adapter whenever a selected root includes .f."""
    from crs_tools.changes import xml_compare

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
                and not xml_compare.file_equal(path,frozen_bytes(frozen,path,before),frozen_bytes(working,path,after))):
            return True
    return False


def opaque_root_references(data,read,keys,platform):
    """Read known structured streams using the actual native root feature."""
    from crs_tools.changes import external_dependencies
    from crs_tools.metadata import native_configuration_reader as root_reader
    from crs_tools.formats import native_metadata

    root=data['root_id'];image=read(set(keys)|{root})
    documents=native_metadata.Parser(image[root].decode('utf-8-sig')).documents()
    common=root_reader.contained_objects(documents,root,platform)[root_reader.ROOT_FEATURE_CLASS]
    owner=dict(kind='Configuration',object_id=root);assets={root:owner,common:owner}
    return {key:external_dependencies.stream_references('Configuration',root,image[root],{key:image[key]},assets)
            for key in keys}


def root_reference_delta(retargeted,links,*,retired):
    """Prove the source candidates and reject only truly deleted targets."""
    result={}
    for key,identities in sorted(retargeted.items()):
        if key not in links:raise ValueError('Missing recompiled root resource: '+key)
        before,after=links[key]
        if not set(identities)<=before:
            raise ValueError('Root resource source reference proof changed: '+key)
        if retired&after:
            raise ValueError('Retired metadata identity remains in a recompiled root resource: '+key)
        result[key]=dict(before=sorted(before-after),after=sorted(after-before))
    return result


def opaque_root_scope(data,frozen,working,snapshot,compound,*,retargeted=()):
    """Select whole, already represented root streams for a structural build."""
    from crs_tools.changes import xml_compare

    root=data['root_id'];routes=opaque_root_routes(data);keys_by_path={}
    for key in routes:
        for path in data['entries'][key]['outputs']:keys_by_path.setdefault(path,[]).append(key)
    for path,key in compound['bindings'].items():
        if key in routes:keys_by_path.setdefault(path,[]).append(key)
    selected={key for key in compound['omitted'].values() if key in routes}|set(retargeted)
    for path,current in snapshot.items():
        row=compound['files'].get(path)
        if row is None or root not in row['owner_ids'] or current['sha256']==row.get('sha256'):continue
        source=frozen_bytes(frozen,path,data['files'][path]) if path in data['files'] else b''
        target=frozen_bytes(working,path,current)
        if xml_compare.file_equal(path,source,target):continue
        keys=keys_by_path.get(path,())
        if row['owner_ids']!=[root] or len(keys)!=1 or opaque_resource_option(routes,keys[0],path) is None:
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


def source_routes(data,frozen,paths,known=None):
    """Reuse declarations already verified in this scan, only for materialized owners."""
    definitions={row['definition']['path']:oid for oid,row in data['objects'].items() if row.get('definition')}
    owners={definitions[path] for path in paths.keys() & definitions.keys()}
    records=frozen_declarations(data,frozen,owners,known=known)
    records.update(resource_source_declarations(data,frozen,paths,definitions,records))
    return whole_resource_routes(records)


def resolve(data,frozen,paths,*,allow_unknown=False,target_routes=None,renamed_paths=None,reoccupied=()):
    routes=source_routes(data,frozen,paths) if target_routes is None else target_routes
    routes={**routes,**opaque_root_routes(data),**opaque_help_routes(data)}
    assets={key.partition('.')[0]:dict(kind=row['kind']) for key,row in routes.items()}
    routes={key:row for key,row in routes.items() if key in data['entries']
            and native_streams.bootstrap_route(assets,key) is not None
            and row['codec']!='ManagedForm' and object_resources.has_companions(row)}
    whole={key:row for key,row in routes.items() if row['path'] in paths}
    companions = object_resources.RouteIndex(whole, companions_only=True)
    renamed_paths=renamed_paths or {};bindings={};rows={};omitted={}
    for name,row in data['files'].items():
        if name in reoccupied:continue
        target=renamed_paths.get(name,name)
        if target in rows:raise ValueError('Compound resource has conflicting relocated source files: '+target)
        rows[target]=row
    for name in sorted(set(paths)-rows.keys()):
        keys = companions.matching(name)
        if not keys:continue
        if len(keys)!=1:raise ValueError('Ambiguous partial compound resource: '+name)
        key=keys.pop();owner=whole[key]['owner_id'];relative_path(name)
        rows[name]=dict(owner_ids=[owner]);bindings[name]=key
    for key,route in whole.items():
        for source in data['entries'][key]['outputs']:
            name=renamed_paths.get(source,source)
            if name in paths or name==route['path']:continue
            if not object_resources.matches(route,name):continue
            if data['files'][source]['owner_ids']!=[route['owner_id']]:raise ValueError('Shared partial compound resource: '+name)
            frozen_file(frozen,source,data['files'][source])
            omitted[name]=key;rows.pop(name)
    # Keep the original coverage identity when no file was moved, added or omitted.
    virtual=dict(data,files=rows) if renamed_paths or reoccupied or bindings or omitted else data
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


def restore_empty_files(cf,current,reference,received,submitted,pending,source,*,platform=None):
    """Retain whole empty files after proving absent or actually empty rows."""
    from crs_tools.formats import cf_records
    from crs_tools.changes import opaque_help
    from crs_tools.changes import opaque_indexes
    from crs_tools.changes import opaque_templates
    from crs_tools.changes import partial_command_interfaces
    candidates={name:row for name,row in reference['files'].items() if name not in current['files']}
    owners={oid for row in candidates.values() for oid in row['owner_ids']};records={}
    for oid in owners:
        definition=current['objects'].get(oid,{}).get('definition')
        if not definition:continue
        name=definition['path'];node=partial.metadata_xml(frozen_bytes(received,name,current['files'][name]),oid)
        records[oid]=dict(id=oid,**definition,node=node)
    total=sum(row['bytes'] for row in current['files'].values())
    root_routes={key:route for key,route in opaque_root_routes(reference).items() if key in current['entries']}
    help_routes=opaque_help.empty_candidates(current,candidates)
    index_routes=opaque_indexes.empty_candidates(current,candidates)
    template_routes=dict(opaque_templates.vacant_binary_routes(current,cf,platform,
        {name for name,row in candidates.items() if row['bytes']==0}).values())
    interface_routes={key:route for key,route in partial_command_interfaces.opaque_registered_routes(
        current,candidates,cf,platform).items() if key in current['entries'] and key in reference['entries']}
    for key,route in {**object_resources.routes(records),**root_routes,**help_routes,**template_routes,**interface_routes,**index_routes}.items():
        name=route['path'];row=candidates.get(name)
        if row is None:continue
        if row['owner_ids']!=[route['owner_id']]:raise ValueError('Ambiguous empty resource ownership')
        entry=current['entries'].get(key)
        if entry is not None:
            if entry['owner_id']!=route['owner_id']:raise ValueError('Empty resource native owner changed')
            if entry['outputs']:continue
        root=pending/'submitted' if name in submitted else source/'xml';selected=submitted.get(name,row)
        raw=frozen_bytes(root,name,selected)
        if not object_resources.empty_file(route,raw):continue
        if key in help_routes:opaque_help.source_owners(current,platform,cf,{key:route})
        if key in index_routes:
            with cf_records.open_cf_records(cf,file_backed=True) as read:
                opaque_indexes.verify_owners(current,read,platform,{key:route})
        image=cf_records.read_records(cf,{key}) if entry is not None else {}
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
    from crs_tools.exports.export_snapshot import write_files

    modules={key:streams[key]['path'] for key in verified_empty if streams[key]['codec']=='Module'}
    if not modules:return
    if len(current['files'])+len(modules)>limits.get('export_files'):
        raise ValueError('Empty resource representations exceed export limits')
    write_files(received,{path:b'' for path in modules.values()},exclusive=True)
    empty_sha=digest(b'');root=current['root_id']
    for key,path in modules.items():
        current['files'][path]=dict(bytes=0,sha256=empty_sha,owner_ids=[root])
        current['entries'][key].update(status='supported',outputs=[path],reason='Verified empty native BSL')
