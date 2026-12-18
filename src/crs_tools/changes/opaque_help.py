"""Compile Help in stock ibcmd using verified native ownership paths."""

from crs_tools.storage.frozen_inputs import frozen_bytes
from xml.etree import ElementTree as ET
from crs_tools.exports.managed_form_export import form_declaration

from crs_tools.changes import bootstrap_context
from crs_tools.metadata import native_identity
from crs_tools.exports import configuration_export as export
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_snapshot
from crs_tools.formats import cf_records
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_streams
from crs_tools.changes import object_resources
from crs_tools.repository import cf_versions
from crs_tools.changes import xml_compare
from crs_tools.runtime.platform_profiles import version_parts


def verify_owner(route,body):
    oid=route['owner_id']
    docs=native.Parser(body.decode('utf-8-sig')).documents()
    name=native.val(native_identity.common_identity(docs,oid)[2])
    if route['name']!=name:
        raise ValueError('Help path differs from native owner identity: '+oid)


def is_help_path(path):
    parts=path.split('/')
    return len(parts)>=4 and len(parts)%2==0 and parts[-2:]==['Ext','Help.xml']


def opaque_help_routes(data,owners=None):
    """Find existing represented Help of a native object without a declaration."""

    if data.get('root_id') is None:return {}
    result={}
    for oid in data['objects'] if owners is None else owners:
        owner=data['objects'][oid]
        if owner['definition'] is not None:continue
        for key in owner['entries']:
            entry=data['entries'][key]
            if entry['status']!='supported' or entry['owner_id']!=oid:continue
            primary=[path for path in entry['outputs'] if is_help_path(path)]
            if len(primary)!=1:continue
            found=route_for_path(data,oid,primary[0])
            if not found or found[0]!=key:continue
            route=found[1]
            if all(object_resources.matches(route,name) and data['files'].get(name,{}).get('owner_ids')==[oid]
                   for name in entry['outputs']):
                result[key]=route
    return result


def canonical_route(oid,kind,name,path):
    rules=[(suffix,row) for suffix,row in native_streams.routes(kind).items() if row['codec']=='Help']
    if not rules:return None
    (suffix,_),=rules
    return oid+suffix,dict(kind=kind,owner_id=oid,codec='Help',path=path,name=name,option='bootstrap-opaque-help')


def route_for_path(data,oid,path):
    if not is_help_path(path):return None
    kind=native_owner_paths.file_kind(data,oid,path)
    if kind is None:return None
    return canonical_route(oid,kind,path.split('/')[-3],path)


def native_routes(data,read,platform,chains,paths,*,root_body=None):
    definitions={path[:-len('/Ext/Help.xml')]+'.xml' for path in paths}
    for oid,kind,name,declaration in native_owner_paths.declarations(data,read,platform,chains,definitions,
            root_body=root_body,label='Help'):
        found=canonical_route(oid,kind,name,declaration[:-4]+'/Ext/Help.xml')
        if not found:continue
        if kind=='Form':
            layout=next((oid+suffix for suffix,row in native_streams.routes(kind).items() if row['codec']=='ManagedForm'),None)
            if layout not in data['entries'] or data['entries'][layout]['owner_id']!=oid:
                raise ValueError('Help owner has no native managed form layout: '+oid)
            native_form_reader.bundle(read(layout)[1])
        key,route=found
        yield key,route,declaration


def new_routes(data,paths,source,platform):
    """Bind new canonical Help files to the verified native ownership chain."""

    names={name for name in paths if is_help_path(name)}
    if not names:return {}
    existing={route['path'] for route in opaque_help_routes(data).values()}
    names.difference_update(existing)
    if not names:return {}
    folders={tuple(name.split('/')[:-2:2]) for name in names}
    classes={cls for (_,cls),kind in native_owner_paths.stored_kinds().items() if any(metadata_structure.folder(kind)==scope[-1] for scope in folders)}
    chains=[]
    for oid,row in data['objects'].items():
        if row['definition'] is not None or row['class_id'] not in classes:continue
        chain=native_owner_paths.owner_chain(data,oid)
        if tuple(metadata_structure.folder(kind) for _,kind,_ in chain) in folders:chains.append(chain)
    if not chains:return {}
    if source is None:raise ValueError('New Help requires its source CF')
    result={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for key,route,_ in native_routes(data,read,platform,chains,names):
            path=route['path']
            if key in data['entries']:
                raise ValueError('Canonical Help slot already has a native stream: '+path)
            if any(value['path']==path for value in result.values()):
                raise ValueError('Ambiguous native Help owner: '+path)
            result[key]=route
    return result


def empty_candidates(data,candidates):
    """Recognize retained explicit clears by file ownership and canonical path."""
    result={}
    for path,row in candidates.items():
        if not is_help_path(path) or len(row['owner_ids'])!=1:continue
        oid,=row['owner_ids']
        owner=data['objects'].get(oid)
        if not owner or owner['definition'] is not None:continue
        found=route_for_path(data,oid,path)
        if found:result[found[0]]=found[1]
    return result


def edited_routes(data,frozen,expected,selected,omitted,file_owners,*,other_files=()):
    """Derive stream-only edits from the same complete bundles used for compilation."""

    candidates=opaque_help_routes(data,selected)
    if not candidates:return {}
    by_owner={route['owner_id']:key for key,route in candidates.items()}
    changed=set(omitted.values())&candidates.keys()
    for name,raw in expected.items():
        if name in other_files:continue
        owners=file_owners[name]
        if len(owners)!=1:continue
        key=by_owner.get(owners[0])
        if key is None:continue
        row=data['files'].get(name)
        if row and row['sha256']==cf_versions.digest(raw):continue
        if row and xml_compare.file_equal(name,frozen_bytes(frozen,name,row),raw):continue
        if not object_resources.matches(candidates[key],name):
            raise ValueError('Partial file requires the source metadata declaration: '+name)
        changed.add(key)
    return {key:candidates[key] for key in sorted(changed)}


def verify_snapshot(key,route,frame,snapshot,before,after):
    native_owner_paths.verify_snapshot(key,route,frame,snapshot,before,after,label='Help')


def carried_changes(data,frozen,working,snapshot,forms,renamed_paths,carried_exports):
    """Resolve whole Help bundles against the paths of verified native forms."""
    working_help={}
    for path in snapshot:
        prefix,separator,_=path.partition('/Ext/Help/')
        if separator:
            working_help.setdefault(prefix+'/Ext/Help.xml',set()).add(path)
        elif is_help_path(path):
            working_help.setdefault(path,set()).add(path)
    for oid,(kind,name,old,new) in forms.items():
        old_path=old.removesuffix('.xml')+'/Ext/Help.xml'
        new_path=new.removesuffix('.xml')+'/Ext/Help.xml'
        key,route=canonical_route(oid,kind,name,old_path)
        target=dict(route,path=new_path)
        paths=working_help.get(new_path)
        if not paths:
            continue
        entry=data['entries'].get(key)
        originals={}
        if entry is not None:
            if entry['status']!='supported' or entry['owner_id']!=route['owner_id'] or old_path not in entry['outputs']:
                raise ValueError('Relocated Help requires the complete readable source bundle: '+old_path)
            for name in entry['outputs']:
                moved=renamed_paths.get(name)
                if not moved or carried_exports.get(moved)!=key or not object_resources.matches(target,moved):
                    raise ValueError('Relocated Help file has an unverified target path: '+name)
                originals[moved]=frozen_bytes(frozen,name,data['files'][name])
        if not originals and new_path not in paths:
            raise ValueError('First relocated Help needs its complete Help.xml: '+new_path)
        submitted={name:frozen_bytes(working,name,snapshot[name]) for name in paths}
        bundle=submitted if new_path in submitted else originals|submitted
        if bundle.keys()==originals.keys() and all(xml_compare.file_equal(name,raw,originals[name]) for name,raw in bundle.items()):
            continue
        empty=object_resources.empty_file(target,bundle[new_path])
        if empty and len(bundle)!=1:
            raise ValueError('Empty resource has supplied companion files: '+new_path)
        yield key,route,target,bundle,set(originals),empty


def source_owners(data,platform,source,routes):
    root=data['root_id']
    chains=[native_owner_paths.owner_chain(data,route['owner_id']) for route in routes.values()]
    if not all(chains):raise ValueError('Help owner has no canonical native registration')
    with cf_records.open_cf_records(source,file_backed=True) as read:
        root_body=read(root)[1]
        found=list(native_routes(data,read,platform,chains,{route['path'] for route in routes.values()},root_body=root_body))
    if {key:route for key,route,_ in found}!=routes:
        raise ValueError('Help path differs from native owner identity')
    return root_body,{key:path for key,_,path in found}


def verify_current_ancestors(data,routes,rows,state,objects):
    native_owner_paths.verify_current_ancestors(data,routes,rows,state,objects,label='Help')


def lifecycle_context(plan,root):
    """A standalone stream lifecycle needs the root snapshot, with no XML context."""

    owners=object_resources.opaque_resource_owners(plan)
    if plan.get('opaque_help_streams') and owners==set(plan['object_ids']) and not plan['new_ids'] and not plan['removed_ids']:
        return dict(schema=1,kind='opaque-help-stream-context',object_ids=[root])
    return None


def reference_context(data,inputs,source,platform,routes,*,managed_forms=None):
    """Provide identities for existing CommonForm references in compiler input."""
    forms={key:route for key,route in routes.items() if route['kind']=='CommonForm'}
    declarations={}
    if forms:
        _,paths=source_owners(data,platform,source,forms)
        declarations.update((route['owner_id'],(route['name'],paths[key])) for key,route in forms.items())
    managed={key:route for key,route in (managed_forms or {}).items() if route['kind']=='CommonForm'}
    if managed:
        from crs_tools.changes.partial_form_files import verify_opaque_paths

        for oid,path in verify_opaque_paths(data,source,platform,managed).items():
            identity=(path.rsplit('/',1)[1][:-4],path)
            if declarations.setdefault(oid,identity)!=identity:
                raise ValueError('Conflicting native CommonForm identity: '+oid)
    if not declarations:return data,inputs,set()
    objects={**data['objects']}
    files={**inputs};owners=set()
    version='2.20' if version_parts(platform)[:2]<=(8,3) else '2.21'
    for oid,(name,path) in declarations.items():
        if path in files or objects[oid]['definition'] is not None:
            raise ValueError('CommonForm context would replace a real declaration: '+oid)
        objects[oid]=dict(objects[oid],definition=dict(path=path,kind='CommonForm',name=name))
        files[path]=form_declaration(oid,name,version)
        owners.add(oid)
    return dict(data,objects=objects),files,owners


def compiler_declarations(data,platform,source,routes):
    body,_=source_owners(data,platform,source,routes)
    _,files=bootstrap_context.root_context_inputs(data,body,platform,{},with_dependencies=False)
    configuration=ET.fromstring(files['Configuration.xml'])
    children=configuration[0].find(export.Q+'ChildObjects')
    version=configuration.get('version')
    prefixes={}
    for key,route in routes.items():
        oid=route['owner_id']
        # All registered Help routes share ibcmd's page and attachment codec.
        # A temporary form supplies just that codec, even for an original
        # owner whose declaration requires generated types or dependencies.
        name='Help_'+oid.replace('-','')
        path='CommonForms/'+name
        prefixes[key]=path+'/Ext/Help'
        ET.SubElement(children,export.Q+'CommonForm').text=name
        files[path+'.xml']=form_declaration(oid,name,version)
    files['Configuration.xml']=ET.tostring(configuration,encoding='utf-8',xml_declaration=True)
    return files,prefixes


def compile_help(compiler,source,work,platform,data,frozen,expected,routes,*,removed=(),target_paths=None):
    declarations,prefixes=compiler_declarations(data,platform,source,routes)
    names={key:route['owner_id']+'.1' for key,route in routes.items()}
    existing=routes.keys()&data['entries'].keys()
    removed=set(removed)
    original=cf_records.read_records(source,existing) if existing else {}
    target_paths=target_paths or {}
    before={};after={}
    for key,route in routes.items():
        length=len(route['path'])-len('.xml')
        for name in data['entries'].get(key,{}).get('outputs',()):
            before[prefixes[key]+name[length:]]=frozen_bytes(frozen,name,data['files'][name])
        if key not in removed:
            target=dict(route,path=target_paths.get(key,route['path']))
            target_length=len(target['path'])-len('.xml')
            for name,raw in expected.items():
                if object_resources.matches(target,name):after[prefixes[key]+name[target_length:]]=raw

    def build(label,files,records):
        directory=work/(label+'-help-source')
        output=work/(label+'-help.cf')
        export_snapshot.write_files(directory,declarations|files,exclusive=True)
        compiler.execute('cf','bootstrap',directory,output,'--platform',platform,'--base-free')
        return cf_records.read_records(output,records)

    if existing:
        proved=build('original',before,{names[key] for key in existing})
        for key in existing:
            if not object_resources.source_values_equal(routes[key],original[key],proved[names[key]]):
                raise ValueError('Frozen XML does not reproduce the native Help stream: '+key)
    compiled_names={key:name for key,name in names.items() if key not in removed}
    if not compiled_names:return cf_records.read_records(source,{'root','versions'}),{}
    compiled=build('edited',after,set(compiled_names.values())|{'root','versions'})
    updates={key:compiled[artifact] for key,artifact in compiled_names.items()}
    return dict(updates,root=compiled['root'],versions=compiled['versions']),compiled_names
