"""Compile whole template assets without replacing their native owners."""

from frozen_inputs import frozen_bytes
from xml.etree import ElementTree as ET

import bootstrap_context
import configuration_export as export
import export_snapshot
import cf_records, ibcmd_backend
import metadata_identifiers
import native_metadata as native
import native_owner_paths
import native_streams
import object_resources
import xml_compare


OPTION = 'bootstrap-opaque-template'
BINARY_PATH = '/Ext/Template.bin'


def declaration(oid, kind, name, template_type, version):
    wrapper = ET.Element(export.Q+'MetaDataObject', version=version)
    metadata = ET.SubElement(wrapper, export.Q+kind, uuid=oid)
    properties = ET.SubElement(metadata, export.Q+'Properties')
    ET.SubElement(properties, export.Q+'Name').text = name
    ET.SubElement(properties, export.Q+'Synonym')
    ET.SubElement(properties, export.Q+'Comment')
    ET.SubElement(properties, export.Q+'TemplateType').text = template_type
    return ET.tostring(wrapper, encoding='utf-8', xml_declaration=True)


def working_assets(snapshot):
    working_templates = {}
    for path in snapshot:
        prefix, separator, _ = path.rpartition('/Ext/Template')
        if separator:
            working_templates.setdefault(prefix+'.xml', set()).add(path)
    return working_templates


def template_rule(kind):
    rule, = ((suffix, row) for suffix, row in native_streams.routes(kind).items()
             if row['codec']=='Template')
    return rule


def native_route(oid, kind, name, definition, body):
    template_type = native_streams.TEMPLATE_TYPES.get(native_streams.template_content_code(kind,body))
    if template_type is None:
        return None
    suffix, rule = template_rule(kind)
    node = ET.fromstring(declaration(oid,kind,name,template_type,'2.21'))[0]
    path = native_streams.export_path(dict(kind=kind,path=definition,node=node),rule)
    return oid+suffix,dict(kind=kind,owner_id=oid,codec='Template',name=name,template_type=template_type,
                         path=path,definition=definition,option=OPTION)


def vacant_binary_routes(data, source, platform, paths):
    """Resolve a submitted file or retained empty file against an absent native slot."""
    names = {path[:-len(BINARY_PATH)]+'.xml' for path in paths if path.endswith(BINARY_PATH)}
    if not names:
        return {}
    folders = {tuple(path.split('/')[0::2]) for path in names}
    classes = {metadata_identifiers.class_id(kind) for kind in ('Template','CommonTemplate')}
    chains = []
    for oid, row in data['objects'].items():
        if row['class_id'] not in classes or row['definition'] is not None:
            continue
        chain = native_owner_paths.owner_chain(data,oid)
        if tuple(export.folder(kind) for _,kind,_ in chain) in folders:
            chains.append(chain)
    if not chains:
        return {}
    routes = {}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid, kind, name, definition in native_owner_paths.declarations(data,read,platform,chains,names,label='Template'):
            found = native_route(oid,kind,name,definition,read(oid)[1])
            if found is None:
                continue
            key, route = found
            if not object_resources.clears_as_removal(route) or key in data['entries']:
                continue
            if route['path'] in routes:
                raise ValueError('Ambiguous native template path: '+route['path'])
            routes[route['path']] = (key,route)
    return routes


def binary_input(data, frozen, working, snapshot, route, target):
    original = data['files'].get(route['path'])
    if original and (original['owner_ids']!=[route['owner_id']] or original['bytes']):
        raise ValueError('Binary template has an unverified empty source file: '+route['path'])
    if target not in snapshot:
        return frozen_bytes(frozen,route['path'],original)
    return frozen_bytes(working,target,snapshot[target])


def stationary_changes(data, frozen, working, snapshot, source, platform):
    """Find existing opaque template owners by their recorded resource files."""
    paths = working_assets(snapshot)
    if not paths:
        return [], set()
    classes = {metadata_identifiers.class_id(kind):kind for kind in ('Template','CommonTemplate')}
    candidates = {}
    exports = {}
    for path, files in paths.items():
        edited = any(snapshot[name]['sha256']!=data['files'].get(name,{}).get('sha256') for name in files)
        for extension in ('.xml','.txt','.bin'):
            primary = path.removesuffix('.xml')+'/Ext/Template'+extension
            owners = data['files'].get(primary,{}).get('owner_ids',())
            if len(owners)!=1:
                continue
            oid, = owners
            owner = data['objects'][oid]
            kind = classes.get(owner['class_id'])
            if kind is None or owner['definition'] is not None or native_owner_paths.file_kind(data,oid,primary)!=kind:
                continue
            suffix, _ = template_rule(kind)
            key = oid+suffix
            entry = data['entries'].get(key)
            if (not entry or entry['owner_id']!=oid or entry['status']!='supported' or primary not in entry['outputs']):
                continue
            if edited or (primary in files and set(entry['outputs'])-files):
                if oid in candidates:
                    raise ValueError('Ambiguous native template resource: '+path)
                candidates[oid] = (kind,path)
                exports.update((name,key) for name in entry['outputs'])
    bodies = cf_records.read_records(source,candidates) if candidates else {}
    templates = {oid:(kind,path.rsplit('/',1)[-1][:-4],path,path,bodies[oid])
                 for oid,(kind,path) in candidates.items()}
    edits = []
    equivalent = set()
    for key, route, bundle, originals in whole_bundles(data,frozen,working,snapshot,templates,{},exports,assets=paths):
        if same_bundle(bundle, originals):
            equivalent.update(bundle.keys() & snapshot.keys())
        else:
            edits.append((key,route,bundle,set(originals)))
    binary_paths = {name for name, row in snapshot.items() if row['bytes'] and name.endswith(BINARY_PATH)
                    and not data['files'].get(name,{}).get('bytes')}
    for path, (key,route) in vacant_binary_routes(data,source,platform,binary_paths).items():
        raw = binary_input(data,frozen,working,snapshot,route,path)
        edits.append((key,route,{path:raw},set()))
    return edits, equivalent


def same_bundle(bundle, originals):
    return (bundle.keys()==originals.keys()
            and all(xml_compare.file_equal(item,raw,originals[item]) for item,raw in bundle.items()))


def cleared(route, path, bundle):
    return (object_resources.clears_as_removal(route) and path in bundle
            and object_resources.empty_file(route,bundle[path]))


def whole_bundles(data, frozen, working, snapshot, templates, renamed_paths, exports, *, assets=None):
    origins = {new:old for old,new in renamed_paths.items()}
    working_templates = working_assets(snapshot) if assets is None else assets
    for oid, (kind, name, old_path, new_path, body) in templates.items():
        candidates = working_templates.get(new_path,())
        if not candidates and old_path[:-4]+BINARY_PATH not in data['files']:
            continue
        suffix, _ = template_rule(kind)
        key = oid+suffix
        has_edits = any(snapshot[path]['sha256']!=data['files'].get(origins.get(path,path),{}).get('sha256')
                        for path in candidates)
        if old_path==new_path and not has_edits and not any(exports.get(path)==key for path in candidates):
            continue
        found = native_route(oid,kind,name,old_path,body)
        if found is None:
            if has_edits:
                raise ValueError('Unsupported native template type: '+old_path)
            continue
        _, route = found
        path = route['path']
        target = new_path[:-4]+path[len(old_path)-4:]
        if (key not in data['entries'] and old_path!=new_path and object_resources.clears_as_removal(route)
                and (target in candidates or path in data['files'])):
            yield key,route,{target:binary_input(data,frozen,working,snapshot,route,target)},{}
            continue
        if not candidates:
            continue
        if renamed_paths.get(path,path)!=target or exports.get(target)!=key or data['entries'][key]['owner_id']!=oid:
            if has_edits:
                raise ValueError('Template needs its verified original resource: '+path)
            continue
        destination = dict(route,path=target)
        originals = {}
        for original in data['entries'][key]['outputs']:
            moved = renamed_paths.get(original,original)
            if (exports.get(moved)!=key or data['files'][original]['owner_ids']!=[oid]
                    or not object_resources.matches(destination,moved)):
                raise ValueError('Template file has an unverified target path: '+original)
            originals[moved] = frozen_bytes(frozen, original, data['files'][original])
        submitted = {item:frozen_bytes(working,item,snapshot[item])
                     for item in candidates if object_resources.matches(destination,item)}
        bundle = submitted if target in submitted else originals|submitted
        yield key, route, bundle, originals


def source_owners(data, source, platform, routes):
    chains = [native_owner_paths.owner_chain(data, route['owner_id']) for route in routes.values()]
    if not all(chains):
        raise ValueError('Template has no canonical native registration')
    paths = {route['definition'] for route in routes.values()}
    with cf_records.open_cf_records(source, file_backed=True) as read:
        root_body = read(data['root_id'])[1]
        owners = set(native_owner_paths.declarations(data, read, platform, chains, paths,
                                                     root_body=root_body, label='Template'))
        for route in routes.values():
            oid = route['owner_id']
            if (oid,route['kind'],route['name'],route['definition']) not in owners:
                raise ValueError('Template path differs from native owner identity: '+oid)
            code = native_streams.template_content_code(route['kind'], read(oid)[1])
            if native_streams.TEMPLATE_TYPES.get(code)!=route['template_type']:
                raise ValueError('Template type differs from native owner definition: '+oid)
    return root_body


def compile_common_properties(compiler, work, platform, root, root_body, record):
    """Compile the two common properties in a plain template declaration."""
    root_definition=dict(definition=None,parent_id=native.ZERO,
                         class_id=metadata_identifiers.class_id('Configuration'))
    _,inputs=bootstrap_context.root_context_inputs(dict(root_id=root,objects={root:root_definition}),
        root_body,platform,{},with_dependencies=False,include_extension=True)
    configuration=ET.fromstring(inputs['Configuration.xml'])
    oid=record['id']
    name=native_streams.asset_component(record['name'])
    ET.SubElement(configuration[0].find(export.Q+'ChildObjects'),export.Q+'CommonTemplate').text=name
    inputs['Configuration.xml']=ET.tostring(configuration,encoding='utf-8')
    donor=ET.fromstring(declaration(oid,'CommonTemplate',name,'TextDocument',configuration.get('version')))
    props=donor[0].find(export.Q+'Properties')
    target=record['node'].find(export.Q+'Properties')
    for field in ('Synonym','Comment'):
        tag=export.Q+field
        value=target.find(tag)
        if value is not None:
            props[list(props).index(props.find(tag))]=value
    inputs['CommonTemplates/'+name+'.xml']=ET.tostring(donor,encoding='utf-8')
    directory,output=work/'source',work/'compiled.cf'
    export_snapshot.write_files(directory,inputs,exclusive=True)
    compiler.execute('cf','bootstrap',directory,output,'--platform',platform,'--base-free')
    return cf_records.read_records(output,{oid})[oid]


def bootstrap(compiler, work, platform, frozen, source, data, root_body, key, route, files, primary,
              *, original_root, available_files=None, include_extension=False):
    oid = route['owner_id']
    name = 'CompilerTemplate_'+oid.replace('-', '')
    path = 'CommonTemplates/'+name
    definition = path+'.xml'
    temporary_path = path+'/Ext/'
    source_path = primary.rsplit('/',1)[0]+'/'
    context, inputs = bootstrap_context.root_context_inputs(data, root_body, platform, {},
        with_dependencies=True, registration_fallback=original_root,include_extension=include_extension)
    xml = ET.fromstring(inputs['Configuration.xml'])
    ET.SubElement(xml[0].find(export.Q+'ChildObjects'), export.Q+'CommonTemplate').text = name
    inputs['Configuration.xml'] = ET.tostring(xml, encoding='utf-8')
    inputs[definition] = declaration(oid,'CommonTemplate',name,route['template_type'],xml.get('version'))
    inputs.update((temporary_path+item.removeprefix(source_path),raw) for item,raw in files.items())
    context['objects'][oid] = dict(context['objects'][oid],parent_id=data['root_id'],
        class_id=metadata_identifiers.class_id('CommonTemplate'),definition=dict(path=definition,kind='CommonTemplate',name=name))
    inputs,_ = bootstrap_context.build(context,frozen,set(),inputs,owners={oid},
        available_files=available_files,source=source,platform=platform)
    pictures={}
    if route['template_type']=='GraphicalSchema':
        import graphical_picture_references

        providers={'CommonPicture.'+row['definition']['name']:oid for oid,row in data['objects'].items()
                   if row.get('definition') and row['definition']['kind']=='CommonPicture'
                   and row['definition']['path'] in inputs}
        name=temporary_path+'Template.xml'
        inputs[name],pictures=graphical_picture_references.project_xml(inputs[name],providers)
    directory = work/'source';output = work/'compiled.cf'
    export_snapshot.write_files(directory,inputs,exclusive=True)
    compiler.execute('cf','bootstrap',directory,output,'--platform',platform,'--base-free')
    result = cf_records.read_records(output,{oid,key,'versions'})
    code = native_streams.template_content_code('CommonTemplate',result.pop(oid))
    if native_streams.TEMPLATE_TYPES.get(code)!=route['template_type']:
        raise ValueError('Template compiler changed native content type: '+route['path'])
    if pictures:
        result[key]=graphical_picture_references.restore_native(result[key],pictures)
    return result


def compile_templates(compiler, source, platform, data, frozen, routes, structure, final_root):
    root = source_owners(data, source, platform, routes)
    before = cf_records.read_records(source,(routes.keys() & data['entries'].keys())|{'versions'})
    versions = before.pop('versions')
    lifecycle = structure['plan'].get('resource_lifecycle',{})
    removed = lifecycle.get('removed_streams',{})
    added = lifecycle.get('new_streams',{})
    records = {}
    for key, route in routes.items():
        work = compiler.work/('template-'+key)
        if key in before:
            originals = {name:frozen_bytes(frozen,name,data['files'][name])
                         for name in data['entries'][key]['outputs']}
            old = bootstrap(compiler,work/'original',platform,frozen,source,data,root,key,route,originals,route['path'],
                            original_root=root)
            if not object_resources.source_values_equal(route,before[key],old[key]):
                raise ValueError('Frozen template files differ from original native content: '+route['path'])
        if key in removed:
            continue
        path = added[key]['path'] if key in added else structure['plan'].get('renamed_paths',{}).get(route['path'],route['path'])
        expected = structure['files']
        files = {name:expected[name] for name in structure['data']['entries'][key]['outputs']}
        target = bootstrap(compiler,work/'target',platform,frozen,source,structure['data'],final_root or root,
                           key,route,files,path,original_root=root,available_files=expected)
        if target[key]!=before.get(key):
            versions = ibcmd_backend.updated_record_versions(versions,target['versions'],{key})
        records[key] = target[key]
    return records, versions
