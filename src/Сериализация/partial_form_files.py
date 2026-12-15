"""Resolve whole managed-form files and verify their native bindings and BSL."""
from frozen_inputs import frozen_bytes, relative as relative_path
import copy
from pathlib import PurePosixPath
from uuid import uuid4

import export_coverage
import cf_records, ibcmd_backend
import native_form_reader
import native_metadata as native
import native_owner_paths
import native_streams
import partial_baseline
import repository_cache
import resource_limits as limits
import xml_compare


OPAQUE_MODULE_OPTION='cf-load-opaque-form-module'
OPAQUE_LAYOUT_OPTION='cf-overlay-opaque-form-layout'


def opaque_routes(data,owners=None):
    """Bind the whole exported form layout and its optional module to one row."""
    routes={}
    if data.get('root_id') is None:return routes
    for key,entry in data['entries'].items():
        oid=entry['owner_id']
        if oid is None or owners is not None and oid not in owners or entry.get('status')!='supported':continue
        owner=data['objects'].get(oid)
        if not owner or owner['definition'] is not None or not key.startswith(oid+'.'):continue
        layouts=[path for path in entry['outputs'] if path.endswith('/Ext/Form.xml')]
        if len(layouts)!=1:continue
        path=layouts[0]
        kind=native_owner_paths.file_kind(data,oid,path)
        if kind not in ('Form','CommonForm') or native_streams.roles(kind,oid,[key])[key]!='managed-form':continue
        module=path[:-4]+'/Module.bsl'
        if set(entry['outputs'])-{path,module} or any(data['files'].get(name,{}).get('owner_ids')!=[oid] for name in entry['outputs']):
            continue
        routes[key]=dict(owner_id=oid,kind=kind,path=path,module=module)
    return routes


def verify_opaque_paths(data,source,platform,routes):
    chains=[native_owner_paths.owner_chain(data,route['owner_id']) for route in routes.values()]
    paths={route['owner_id']:route['path'][:-len('/Ext/Form.xml')]+'.xml' for route in routes.values()}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        found={oid:path for oid,_,_,path in native_owner_paths.declarations(data,read,platform,chains,set(paths.values()),label='Form module')}
    if found!=paths:raise ValueError('Form module path differs from native owner identity')
    return found


def target_paths(route,renamed_paths):
    layout=renamed_paths.get(route['path'],route['path'])
    module=renamed_paths.get(route['module'],layout.removesuffix('.xml')+'/Module.bsl')
    return {route['path']:layout,route['module']:module}


def route_targets(routes,files,renamed_paths):
    """Present whole target files under the verified input paths of their native streams."""
    targets={}
    for route in routes.values():
        for path,target in target_paths(route,renamed_paths).items():
            if target in files:
                targets[path]=files[target]
    return targets


def module_index(directory,base,files,bindings,platform):
    """Index verified whole files for stock cf load's module-only route."""
    dialect='2.21' if tuple(map(int,platform.split('.')[:2]))>=(8,5) else '2.20'
    lines=['# ibcmd-rs tree index 2','base\t'+limits.file_digest(base),'dialect\t'+dialect,'written\t0']
    for name,raw in sorted(files.items()):
        relative_path(name)
        if any(c in name for c in '\t\n\r'):raise ValueError('Invalid compiler index path')
        path=directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        lines.append(repository_cache.digest(raw)+'\t'+bindings.get(name,'-')+'\t0.0\t'+name)
    (directory/'.ibcmd').mkdir();(directory/'.ibcmd/index.tsv').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def verify_module_only(before,after,path,target):
    """The compiler may replace only the native quoted slot containing BSL."""
    def split(raw):
        atom=native_form_reader.bundle(raw)[2]
        text=raw.decode('utf-8-sig')
        return (raw.startswith(b'\xef\xbb\xbf'),text[:atom.start],text[atom.end:]),native.val(atom).encode('utf-8')

    original,_=split(before);compiled,module=split(after)
    if original!=compiled:raise ValueError('Form module compiler changed native layout or service fields: '+path)
    if not xml_compare.file_equal(path,target,module):
        raise ValueError('Compiled partial owner differs from whole target file: '+path)


def layout_dependencies(original,target):
    """Read both complete layouts before choosing how to compile and bind them."""
    import compiled_metadata,xml_metadata_references

    before=xml_metadata_references.read(original.decode('utf-8-sig'))
    after=xml_metadata_references.read(target.decode('utf-8-sig'))
    compiled_metadata.validate_form_xml(target.decode('utf-8-sig'))
    return before,after


def verify_layout_change(before,after,route,original,target,module,*,retargets=None):
    import external_dependencies

    original_refs,target_refs=layout_dependencies(original,target)
    changes_links=original_refs!=target_refs
    old=native_form_reader.bundle(before);new=native_form_reader.bundle(after)
    changed={1,2}|xml_compare.changed_form_sections(route['path'],original,target,native_form_reader.SECTION_SLOTS)
    if retargets:
        from compiled_graph import atoms

        changed.update(index for index in native_form_reader.SECTION_SLOTS
                       if index<len(old) and retargets.keys()&atoms(old[index]))
    if len(old)!=len(new) or any(native.render(left)!=native.render(right)
            for index,(left,right) in enumerate(zip(old,new)) if index not in changed):
        raise ValueError('Form layout compiler changed native service fields: '+route['path'])
    if 3 in changed:
        native_form_reader.attribute_entries(old);native_form_reader.attribute_entries(new)
    if not changes_links:
        old_ids=external_dependencies.stream_ids(route['kind'],b'',before)
        expected_ids={retargets.get(value,value) for value in old_ids} if retargets else old_ids
        if expected_ids!=external_dependencies.stream_ids(route['kind'],b'',after):
            raise ValueError('Compiled opaque form changed native metadata dependencies outside its replacements: '+route['path'])
    original_module=native.val(old[2]).encode('utf-8')
    if xml_compare.file_equal(route['module'],module,original_module) and native.val(old[2])!=native.val(new[2]):
        raise ValueError('Form layout compiler changed unchanged native BSL: '+route['module'])
    if not xml_compare.file_equal(route['module'],module,native.val(new[2]).encode('utf-8')):
        raise ValueError('Compiled partial owner differs from whole target file: '+route['module'])
    return changes_links or bool(retargets)


def verify_opaque_edit(data,frozen,targets,route,before,after,*,retargets=None):
    layout=route['path']
    original=frozen_bytes(frozen,layout,data['files'][layout])
    return verify_form_edit(route,before,after,original,targets,retargets=retargets)


def verify_form_edit(route,before,after,original,targets,*,retargets=None):
    layout=route['path'];module=route['module']
    target=targets.get(layout,original)
    text=targets.get(module)
    if text is None:text=export_coverage._form_module(before).encode('utf-8')
    if not retargets and xml_compare.file_equal(layout,original,target):
        verify_module_only(before,after,module,text)
        return False
    return verify_layout_change(before,after,route,original,target,text,retargets=retargets)


def supplied_form_records(arguments):
    layouts = {key for key, edits in arguments.items() if any(option == '--form-xml' for option, _, _ in edits)}
    return layouts or {key for key, edits in arguments.items() if edits and
                       all(option == 'cf-load-form-module' for option, _, _ in edits)}


def supplied_form_routes(data, arguments, expected):
    routes = {}
    for key, edits in arguments.items():
        owner = data['entries'][key]['owner_id']
        definition = data['objects'][owner]['definition']
        if (definition is None or definition['kind'] not in ('Form', 'CommonForm')
                or native_streams.roles(definition['kind'], owner, [key])[key] != 'managed-form'):
            raise ValueError('form_cf requires existing managed-form edits')
        path = definition['path'].removesuffix('.xml') + '/Ext/Form.xml'
        module = path.removesuffix('.xml') + '/Module.bsl'
        allowed = {('--form-xml', path), ('cf-load-form-module', module)}
        if (not edits or any(row[:2] not in allowed for row in edits)
                or path not in data['entries'][key]['outputs'] or path not in expected):
            raise ValueError('form_cf requires whole existing managed-form files')
        routes[key] = dict(owner_id=owner, kind=definition['kind'], path=path, module=module)
    return routes


def stored_supplied_form_routes(data, structure):
    """Select whole-file edits to retained, represented forms in a lifecycle plan."""
    plan = structure['plan']
    targets = structure['files']
    owners = set(plan['object_ids']) - set(plan['new_ids']) - plan.get('relocated_objects', {}).keys()
    arguments = {}
    for module, (oid, key) in modules(structure['data']).items():
        if oid not in owners or key not in data['entries'] or data['objects'][oid]['definition'] is None:
            continue
        layout = module.removesuffix('/Module.bsl') + '.xml'
        if layout not in targets or layout not in data['entries'][key]['outputs']:
            continue
        edits = [(option, path, targets[path]) for option, path in (('--form-xml', layout), ('cf-load-form-module', module))
                 if path in targets and plan['submitted_files'][path]['sha256'] != data['files'].get(path, {}).get('sha256')]
        if edits:
            arguments[key] = edits
    return supplied_form_routes(data, {key: arguments[key] for key in supplied_form_records(arguments)}, targets)


def created_form_routes(structure):
    """Derive new whole-layout routes from the proposed UUIDs and registrations."""
    from xml.etree import ElementTree as ET

    from configuration_export import Q

    objects = structure['data']['objects']
    targets = structure['files']
    routes = {}
    for oid in structure['plan']['new_ids']:
        owner = objects[oid]
        definition = owner['definition']
        kind = definition['kind']
        if kind not in ('Form', 'CommonForm'):
            continue
        path = definition['path'].removesuffix('.xml') + '/Ext/Form.xml'
        if path not in targets:
            continue
        declaration = ET.fromstring(targets[definition['path']])[0]
        if declaration.findtext(Q+'Properties/'+Q+'FormType') not in (None, 'Managed'):
            continue
        suffix, = (value for value, rule in native_streams.routes(kind).items() if rule['codec'] == 'ManagedForm')
        routes[oid+suffix] = dict(owner_id=oid, kind=kind, path=path, module=path.removesuffix('.xml')+'/Module.bsl')
    return routes


def supplied_created_form_routes(donor, structure):
    """Select new forms that the supplied CF declares by UUID."""
    routes = created_form_routes(structure)
    if not routes:
        return routes
    versions = repository_cache.versions(cf_records.read_records(donor, {'versions'})['versions'])
    return {key: route for key, route in routes.items() if key in versions or route['owner_id'] in versions}


def verify_created_form_module(route, expected, raw):
    module = route['module']
    if not xml_compare.file_equal(module, expected.get(module, b''), export_coverage._form_module(raw).encode('utf-8')):
        raise ValueError('Compiled partial owner differs from whole target file: '+module)


def verify_supplied_form_registrations(original, objects, owners, platform, *, label):
    """Prove that a donor registered each form under the requested native owner."""
    import metadata_identifiers
    import native_collections

    by_parent = {}
    for oid in owners:
        by_parent.setdefault(objects[oid]['parent_id'], set()).add(oid)
    labels = metadata_identifiers.class_labels()
    for parent, children in by_parent.items():
        classes = {objects[oid]['class_id'] for oid in children}
        kind = native_streams.family(labels[objects[parent]['class_id']])
        _, groups, _ = native_collections.groups(original[parent], parent, kind, platform, classes)
        if any(oid not in groups.get(objects[oid]['class_id'], ()) for oid in children):
            raise ValueError('form_cf did not register the '+label+' form with its requested parent: '+parent)


def read_created_form_streams(donor, read_candidate, structure, routes, platform):
    """Bind new donor streams to the declarations and registrations of the plan."""
    data = structure['data']
    objects = data['objects']
    owners = {route['owner_id'] for route in routes.values()}
    parents = {objects[oid]['parent_id'] for oid in owners}
    original = cf_records.read_records(donor, owners | parents | routes.keys() | {'root', 'versions'})
    if str(cf_records.root_identity(original['root'])) != data['root_id']:
        raise ValueError('form_cf belongs to another configuration root')
    compiled = read_candidate(owners)
    versions = repository_cache.versions(original['versions'])
    if not routes.keys() <= versions.keys():
        raise ValueError('form_cf omitted a selected stream version')
    bom = b'\xef\xbb\xbf'
    verify_supplied_form_registrations(original, objects, owners, platform, label='new')
    for key, route in routes.items():
        oid = route['owner_id']
        if original[oid].removeprefix(bom) != compiled[oid].removeprefix(bom):
            raise ValueError('form_cf declaration differs from the requested new form: '+route['path'])
        verify_created_form_module(route, structure['files'], original[key])
    return {key: original[key] for key in routes}, {key: versions[key] for key in routes}


def read_frozen_form_layout(data, frozen, path):
    return frozen_bytes(frozen,path,data['files'][path])


def compile_addressed_appearance(context, routes, files, plan):
    """Keep the original form stream and rewrite only its verified appearance."""
    import form_conditional_appearance
    from collections import ChainMap

    compiled = {}
    styles = {}
    for key,route in routes.items():
        if retarget_pairs(plan.get('form_type_retargets',{}),plan.get('form_path_retargets',{}),key):
            continue
        path = route['path']
        original = read_frozen_form_layout(context.data,context.frozen,path)
        if (form_conditional_appearance.APPEARANCE_TOKEN not in original
                and not form_conditional_appearance.first_rules(original,files[path])):
            continue
        style_links = (form_conditional_appearance.xml_style_references(original)
                       | form_conditional_appearance.xml_style_references(files[path]))
        if style_links:
            names = {name for native,name in style_links if not native}
            style_owners = native_streams.named_style_owners(context.data['objects'],context.root)
            for oid,row in style_owners.items():
                if row['name'] in names:
                    context.declaration(oid)
            frozen = form_conditional_appearance.frozen_style_files(context.data,context.frozen)
            styles = dict(source_styles=form_conditional_appearance.style_colors(frozen),
                          target_styles=form_conditional_appearance.style_colors(ChainMap(files,frozen)))
        raw = context.read({key})[key]
        module = files.get(route['module'],b'')
        if not xml_compare.file_equal(route['module'],module,export_coverage._form_module(raw).encode('utf-8')):
            continue
        updated = form_conditional_appearance.edit_rules(raw,original,files[path],**styles)
        if updated is not None:
            verify_form_edit(route,raw,updated,original,files)
            compiled[key] = updated
    return compiled


def verify_retained_form_streams(supplied, before, root_id, routes, expected, read_layout, *, retargets=None):
    """Verify donor ownership and native fields against pinned original records."""
    owners = {route['owner_id'] for route in routes.values()}
    if root_id is not None and str(cf_records.root_identity(supplied['root'])) != root_id:
        raise ValueError('form_cf belongs to another configuration root')
    bom = b'\xef\xbb\xbf'
    if any(supplied[oid].removeprefix(bom) != before[oid].removeprefix(bom) for oid in owners):
        raise ValueError('form_cf changed the declaration of a selected form')

    from legacy_form_visual_export import retain_column_group_titles, retain_label_titles

    streams = {}
    for key, route in routes.items():
        original = read_layout(route['path'])
        target = expected.get(route['path'],original)
        renamed = retargets.get(key) if retargets else None
        raw = supplied[key]
        module = expected.get(route['module'])
        retain_titles = not renamed and target!=original and (
            module is None or xml_compare.file_equal(
                route['module'],module,export_coverage._form_module(before[key]).encode('utf-8')))
        if retain_titles:
            raw = retain_column_group_titles(before[key],raw,original,target)
        try:
            verify_form_edit(route,before[key],raw,original,expected,retargets=renamed)
        except ValueError:
            if not retain_titles:
                raise
            retained = retain_label_titles(before[key],raw,original,target)
            if retained==raw:
                raise
            verify_form_edit(route,before[key],retained,original,expected)
            raw = retained
        streams[key] = raw
    return streams


def supplied_form_versions(supplied, streams):
    versions = repository_cache.versions(supplied['versions'])
    if not streams.keys()<=versions.keys():
        raise ValueError('form_cf omitted a selected stream version')
    return {key:versions[key] if raw==supplied[key] else str(uuid4()) for key,raw in streams.items()}


def read_supplied_form_streams(source, donor, data, frozen, routes, expected, fingerprints, *, retargets=None):
    owners = {route['owner_id'] for route in routes.values()}
    wanted = owners | routes.keys() | {'root'}
    before = cf_records.read_records(source, wanted, expected_names=fingerprints)
    supplied = cf_records.read_records(donor, wanted | {'versions'})
    root_id = str(cf_records.root_identity(before['root']))
    streams = verify_retained_form_streams(supplied,before,root_id,routes,expected,
        lambda path:read_frozen_form_layout(data,frozen,path),retargets=retargets)
    return streams,supplied_form_versions(supplied,streams)


def addressed_retained_form_routes(data, structure, resources, changed):
    """Select whole bundles whose current owner and layout paths are unchanged."""
    selected = set(structure['plan']['object_ids'])
    targets = structure['files']
    arguments = {}
    for key in resources['whole'] & changed & data['entries'].keys():
        route = resources['routes'][key]
        path = route['path']
        if (route['codec'] == 'ManagedForm' and route['owner_id'] in selected
                and path in targets and path in data['entries'][key]['outputs']):
            arguments[key] = [('--form-xml', path, targets[path])]
    return supplied_form_routes(data, arguments, targets)


def read_registered_form_streams(donor, data, routes, expected, platform, read_source, read_layout, *,
                                 retargets=None, require_donor_root=True):
    """Bind whole form edits to current native bodies, registrations and donor versions."""
    owners = {route['owner_id'] for route in routes.values()}
    objects = data['objects']
    parents = {objects[oid]['parent_id'] for oid in owners}
    before = read_source(owners | routes.keys())
    root_id = data['root_id'] if require_donor_root else None
    service = {'root', 'versions'} if require_donor_root else {'versions'}
    supplied = cf_records.read_records(donor, owners | parents | routes.keys() | service)
    with_modules = {route['module']: expected.get(route['module'], b'') for route in routes.values()}
    from collections import ChainMap

    streams = verify_retained_form_streams(supplied,before,root_id,routes,ChainMap(with_modules,expected),
                                          read_layout,retargets=retargets)
    verify_supplied_form_registrations(supplied, objects, owners, platform, label='existing')
    return streams,supplied_form_versions(supplied,streams)


def bootstrap_layout(compiler,work,data,frozen,root_body,platform,key,route,before,original,target,module,*,target_context=None,
                     retargets=None,source_files=None,include_extension=False):
    """A complete stock build is usable only if the original native form is reversible."""
    from xml.etree import ElementTree as ET
    import bootstrap_context,configuration_export,metadata_identifiers,opaque_help

    oid=route['owner_id'];name='CompilerForm_'+oid.replace('-','')
    path='CommonForms/'+name
    declaration=path+'.xml';layout=path+'/Ext/Form.xml'
    original_refs,target_refs=layout_dependencies(original,target)

    def build(label,xml,refs,inputs_context):
        basis,configuration,available=inputs_context
        with_dependencies=any(refs)
        context,inputs=bootstrap_context.root_context_inputs(basis,configuration,platform,{},
            with_dependencies=with_dependencies,registration_fallback=root_body,include_extension=include_extension)
        root=ET.fromstring(inputs['Configuration.xml']);q=configuration_export.Q
        ET.SubElement(root[0].find(q+'ChildObjects'),q+'CommonForm').text=name
        inputs['Configuration.xml']=ET.tostring(root,encoding='utf-8')
        inputs[declaration]=opaque_help.form_declaration(oid,name,root.get('version'))
        inputs[layout]=xml
        if module:inputs[path+'/Ext/Form/Module.bsl']=module
        directory=work/(label+'-source')
        output=work/(label+'.cf')
        if with_dependencies:
            context['objects'][oid]=dict(context['objects'][oid],parent_id=basis['root_id'],
                class_id=metadata_identifiers.class_id('CommonForm'),definition=dict(path=declaration,kind='CommonForm',name=name))
            try:inputs,_=bootstrap_context.build(context,frozen,set(),inputs,owners={oid},available_files=available)
            except ValueError:return None
        ibcmd_backend.write_bootstrap_source(directory,inputs,form_paths={layout})
        compiler.execute('cf','bootstrap',directory,output,'--platform',platform,'--base-free')
        return output

    try:
        original_context=data,root_body,source_files
        output=build('original',original,original_refs,original_context)
        if output is None:return None
        old=cf_records.read_records(output,{key})[key]
        if native.render(native_form_reader.bundle(old))!=native.render(native_form_reader.bundle(before)):return None
        output=build('target',target,target_refs,target_context or original_context)
        if output is None:return None
        result=cf_records.read_records(output,{key,'versions'})
        try:verify_layout_change(before,result[key],route,original,target,module,retargets=retargets)
        except ValueError:return None
        rendered=work/'exported'
        compiler.export_configuration(output,rendered,platform,allow_partial=True)
        if not (rendered/layout).is_file() or not xml_compare.file_equal(route['path'],target,(rendered/layout).read_bytes()):return None
        return result
    except ibcmd_backend.CompilationRejected:
        return None


def compile_opaque_forms(compiler,source,work,platform,data,frozen,routes,targets,*,final_data=None,final_root=None,
                         final_files=None,retargets=None,source_files=None):
    verify_opaque_paths(data,source,platform,routes)
    before=cf_records.read_records(source,routes.keys()|{'versions'})
    retargets=retargets or {}
    available=data['files'] if source_files is None else source_files

    def original_file(path):
        if source_files is not None:
            return source_files[path]
        return frozen_bytes(frozen,path,data['files'][path])

    originals={};bindings={};layouts={};modules={}
    for key,route in routes.items():
        path=route['path'];module=route['module']
        originals[path]=original_file(path)
        bindings[path]=key
        old=b''
        if module in available:
            old=original_file(module)
            originals[module]=old;bindings[module]=key
        actual=export_coverage._form_module(before[key]).encode('utf-8')
        if not xml_compare.file_equal(module,old,actual):
            raise ValueError('Frozen XML basis differs from the native form module: '+module)
        if key in retargets or path in targets and not xml_compare.file_equal(path,originals[path],targets[path]):
            layouts[key]=(path,actual)
        if module in targets and not xml_compare.file_equal(module,old,targets[module]):modules[key]=module
    records=dict(before);overlay=[]
    root_body=None
    for key,(path,module) in layouts.items():
        old=originals[path];target=targets[path]
        if root_body is None:root_body=cf_records.read_records(source,{data['root_id']})[data['root_id']]
        target_files = targets if final_files is None else final_files
        target_context=(final_data,final_root or root_body,target_files) if final_data is not None else None
        rebuilt=bootstrap_layout(compiler,work/('layout-'+key),data,frozen,root_body,platform,
            key,routes[key],before[key],old,target,module,target_context=target_context,retargets=retargets.get(key),
            source_files=source_files)
        if rebuilt is not None:
            records['versions']=ibcmd_backend.updated_record_versions(records['versions'],rebuilt['versions'],{key})
            records[key]=rebuilt[key]
            continue
        old_refs,new_refs=layout_dependencies(old,target)
        if key in retargets or old_refs!=new_refs:
            raise ValueError('Changed metadata dependencies require a verified complete form build: '+path)
        overlay_path=work/(key+'-form.xml')
        overlay_path.write_bytes(target)
        overlay.extend(['--form-xml',key+'='+str(overlay_path)])
    base=work/'original-form-records.cf'
    if overlay or modules:cf_records.write_fragment(base,records)
    if overlay:
        output=work/'edited-form-layouts.cf'
        compiler.execute('cf','overlay',base,output,'--platform',platform,*overlay)
        records=cf_records.read_fragment(output)
        base=output
    after=records
    if modules:
        output=work/'edited-form-records.cf'
        directory=work/'opaque-form-modules'
        directory.mkdir()
        indexed={name for key in modules for name in (routes[key]['path'],modules[key])}
        module_index(directory,base,{name:targets.get(name,originals[name]) if name.endswith('/Ext/Form.xml') else originals[name]
            for name in indexed&originals.keys()},bindings,platform)
        for name in modules.values():
            path=directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(targets[name])
        compiler.execute('cf','load',directory,output,'--base',base,'--platform',platform)
        after=cf_records.read_fragment(output)
        for key,path in modules.items():
            original=records[key] if key in layouts else before[key]
            verify_module_only(original,after[key],path,targets[path])
    if after.keys()!=before.keys():raise ValueError('Form module compiler changed record inventory')
    for key,(path,module) in layouts.items():
        verify_layout_change(before[key],after[key],routes[key],originals[path],targets[path],
            targets[modules[key]] if key in modules else module,retargets=retargets.get(key))
    return after


def edited_opaque_routes(data,frozen,expected,selected):
    result={}
    for key,route in opaque_routes(data,selected).items():
        path=route['path']
        module=route['module']
        if path not in expected and module not in expected:continue
        previous=frozen_bytes(frozen,module,data['files'][module]) if module in data['files'] else b''
        original=frozen_bytes(frozen,path,data['files'][path])
        layout_changed=path in expected and not xml_compare.file_equal(path,original,expected[path])
        module_changed=module in expected and not xml_compare.file_equal(module,previous,expected[module])
        if not (layout_changed or module_changed):continue
        if layout_changed:layout_dependencies(original,expected[path])
        if module_changed and len(expected[module])>limits.get('module_bytes'):raise ValueError('Partial module exceeds module_bytes')
        result[key]=route
    return result


def modules(data):
    return partial_baseline.preparation_index(data, _build_modules)


def _build_modules(data):
    definitions={oid:row['definition'] for oid,row in data['objects'].items()
        if row.get('definition') and row['definition']['kind'].endswith('Form')}
    by_owner={oid:[] for oid in definitions}
    for name,entry in data['entries'].items():
        if entry['owner_id'] in by_owner:by_owner[entry['owner_id']].append((name,entry))
    result={}
    for oid,definition in definitions.items():
        directory=PurePosixPath(definition['path']).with_suffix('')/'Ext'
        layout=str(directory/'Form.xml');module=str(directory/'Form/Module.bsl')
        keys=[name for name,entry in by_owner[oid] if layout in entry['outputs']
              and native_streams.roles(definition['kind'],oid,[name])[name]=='managed-form']
        if len(keys)>1:raise ValueError('Ambiguous partial form body record')
        if keys:result[module]=(oid,keys[0])
    for key,route in opaque_routes(data).items():
        module=route['module']
        if module in result:raise ValueError('Ambiguous partial form module path: '+module)
        result[module]=(route['owner_id'],key)
    return result


def layouts(data):
    return {key:(owner,module.removesuffix('/Form/Module.bsl')+'/Form.xml')
            for module,(owner,key) in modules(data).items()}


def relocated_layouts(data, plan, expected, updated, excluded):
    """Find whole represented form bundles that follow the same declaration."""
    moves = plan.get('relocated_objects', {})
    if not moves:
        return {}
    paths = plan.get('renamed_paths', {})
    layouts = {}
    for module, (oid, key) in modules(data).items():
        if oid not in moves or key not in updated or key in excluded:
            continue
        old, new = moves[oid]['before'], moves[oid]['after']
        if old['name'] != new['name'] or old['path'] == new['path']:
            continue
        layout = old['path'].removesuffix('.xml')+'/Ext/Form.xml'
        target = new['path'].removesuffix('.xml')+'/Ext/Form.xml'
        entry = data['entries'][key]
        if (entry['status'] != 'supported' or layout not in entry['outputs']
                or set(entry['outputs'])-{layout,module} or paths.get(layout) != target or target not in expected):
            continue
        target_module = target.removesuffix('.xml')+'/Module.bsl'
        if module in entry['outputs'] and (paths.get(module) != target_module or target_module not in expected):
            continue
        layouts[key] = (oid, target, target_module)
    return layouts


def verified_relocated_layouts(report, directory, layouts, files):
    """Confirm each retained stream produced its whole submitted bundle."""
    rows = {row['logical_key']: row for row in report['export']['storage']['entries']}
    root = directory.resolve()
    preserved = set()
    for key, (_, layout, module) in layouts.items():
        row = rows.get(key)
        if (not row or row['disposition'] != 'supported' or layout not in row['outputs']
                or set(row['outputs'])-({layout,module} & files.keys())):
            continue
        bundle = {layout,module} & files.keys()
        if module not in bundle and (directory/module).exists():
            continue
        if all((path := directory/name).is_file() and not path.is_symlink()
               and root in path.resolve().parents
               and path.stat().st_size <= limits.get('export_file_bytes')
               and xml_compare.file_equal(name, files[name], path.read_bytes()) for name in bundle):
            preserved.add(key)
    return preserved


def frozen_form_companions(data,frozen,snapshot,selected,form_modules,*,renamed_paths=None):
    """Recover missing files of an explicitly edited supported form."""
    files = data['files']
    moved = renamed_paths or {}
    result = {}
    for module,(owner,key) in form_modules.items():
        if owner not in selected:
            continue
        entry = data['entries'][key]
        if entry['status']!='supported':
            continue
        definition = data['objects'][owner]['definition']
        names = set(entry['outputs'])
        if definition is not None:
            names.add(definition['path'])
        elif module in snapshot or any(path in snapshot for path in names if path.endswith('/Ext/Form.xml')):
            names.update(name for row in data['entries'].values() if row['owner_id']==owner and row.get('status')=='supported'
                         for name in row['outputs'] if files.get(name,{}).get('owner_ids')==[owner])
        targets = {moved.get(name,name):name for name in names}
        moved_declaration = definition is not None and definition['path'] in moved
        if not moved_declaration and not any(
                targets.get(name,name)!=name or snapshot[name]['sha256']!=files.get(name,{}).get('sha256')
                for name in (targets.keys()|{module}) & snapshot.keys()):
            continue
        if any(name not in files or files[name]['owner_ids']!=[owner] for name in names):
            continue
        for target in targets.keys()-snapshot.keys():
            name=targets[target]
            result[target] = owner,frozen_bytes(frozen,name,files[name])
    return result


def attribute_chains(form,attributes):
    """Read typed native chains by the declared names and MainAttribute flags."""
    import native_form_reader
    from native_metadata import render,val

    matches = {}
    for entry in native_form_reader.attribute_entries(form):
        name = val(entry[3])
        if attributes.get(name) != val(entry[10]) or not native_form_reader.single_reference_id(entry[5]):
            continue
        if name in matches:
            raise ValueError('Duplicate native form attribute name: '+name)
        matches[name] = entry
    native = native_form_reader.chains_for_entries(form,list(matches.values()))
    return {name:native[render(entry[1])] for name,entry in matches.items()}


def path_retargets(root,form,replacements):
    """Corroborate the retired UUID in a native chain with a named XML path."""
    from compiled_dependencies import UUID_BYTES
    from native_form_reader import Q as q

    declared = {entry.get('name'):entry for entry in root.findall(q+'Attributes/'+q+'Attribute') if entry.get('name')}
    members = {name:set() for name in declared}
    for node in root.iter(q+'DataPath'):
        name,_,relative = (node.text or '').strip().partition('.')
        if relative and name in members:
            members[name].update(part.partition('[')[0] for part in relative.split('.'))
    for name,entry in declared.items():
        prefix = name+'.'
        paths = [(node.text or '').strip() for node in entry.findall(q+'UseAlways/'+q+'Field')]
        paths.extend(node.get('table','').strip() for node in entry.findall(q+'Columns/'+q+'AdditionalColumns'))
        members[name].update(part.partition('[')[0] for path in paths if path.startswith(prefix)
                             for part in path[len(prefix):].split('.'))
    leaves = {old:(new,qualified.rsplit('.',1)[-1]) for old,(new,qualified) in replacements.items()}
    candidates = {name:{old:new for old,(new,leaf) in leaves.items() if leaf in fields or 'Total'+leaf in fields}
                  for name,fields in members.items() if fields}
    attributes = {name:'1' if declared[name].findtext(q+'MainAttribute')=='true' else '0'
                  for name,pairs in candidates.items() if pairs}
    if not attributes:
        return {}
    result = {}
    for name,chains in attribute_chains(form,attributes).items():
        native = {match[0].decode('ascii').lower() for chain in chains for part in chain
                  for match in UUID_BYTES.finditer(part.encode('utf-8'))}
        pairs = {old:new for old,new in candidates[name].items() if old in native}
        if pairs:
            result[name] = attributes[name],pairs
    return result


def dynamic_table_retargets(root,scopes,form,replacements):
    """Pair a declared MainTable with the same attribute's native table UUID."""
    from form_attribute_types import dynamic_declarations
    from native_form_reader import dynamic_list_tables

    declared = dynamic_declarations(root,scopes)
    if not declared:
        return {},{}
    tables,pairs = {},{}
    for name,(main,old) in dynamic_list_tables(form).items():
        if old not in replacements or name not in declared:
            continue
        xml_main,path = declared[name]
        new,qualified = replacements[old]
        if main == xml_main and (path == qualified or path.startswith(qualified+'.')):
            tables[name] = old
            pairs[old] = new
    return tables,pairs


def replacement_retargets(data,frozen,working,snapshot,source,aliases,replacements,excluded,*,renamed_paths=None,
                          carried_paths=None):
    """Prove retired bindings in whole managed layouts at their old or new paths."""
    import native_form_reader
    import xml_namespaces
    from compiled_dependencies import UUID_BYTES
    from compiled_graph import atoms
    from metadata_type_references import type_ids
    from xml_metadata_references import read as xml_references, replacement_names

    type_proofs,path_proofs,files = {},{},{}
    replaced = {old for old,_ in aliases.values()}|replacements.keys()
    if not replaced:
        return type_proofs,path_proofs,files
    renamed_paths = renamed_paths or {}
    carried_paths = carried_paths or {}
    candidates = {oid.encode('ascii') for oid in replaced}
    style_replacements = {old:(new,name) for old,(new,name) in replacements.items()
                          if name.startswith('StyleItem.')}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for module,(oid,key) in modules(data).items():
            definition = data['objects'][oid]['definition']
            entry = data['entries'][key]
            layout = str(PurePosixPath(module).parents[1]/'Form.xml')
            target_layout = renamed_paths.get(layout,layout)
            moved = target_layout != layout
            carried = carried_paths.get(target_layout) == key
            if (oid in excluded and not moved) or (moved and not carried and target_layout not in snapshot):
                continue
            declaration = definition['path'] if definition is not None else None
            target_module = target_layout.removesuffix('.xml')+'/Module.bsl'
            names = set(entry['outputs'])
            if declaration is not None:names.add(declaration)
            checked = names-{module}
            if moved:
                # The lifecycle verifies the renamed declaration separately.
                checked.difference_update((declaration,layout))
            destinations = ((name,renamed_paths.get(name,name)) for name in checked)
            if (entry['status'] != 'supported'
                    or any(name not in data['files'] or data['files'][name]['owner_ids'] != [oid]
                           for name in names)
                    or any(new in snapshot and snapshot[new]['sha256'] != data['files'][name]['sha256']
                           for name,new in destinations if new in snapshot)):
                continue
            module_edit = target_module not in carried_paths and target_module in snapshot and (
                module not in names or snapshot[target_module]['sha256']!=data['files'][module]['sha256'])
            native = read(key)[1]
            if not any(match[0].lower() in candidates for match in UUID_BYTES.finditer(native)):
                continue
            raw = frozen_bytes(frozen,layout,data['files'][layout])
            if moved and not carried and snapshot[target_layout]['sha256'] != data['files'][layout]['sha256']:
                target = frozen_bytes(working,target_layout,snapshot[target_layout])
                original_links, target_links = layout_dependencies(raw,target)
                if original_links != target_links:
                    continue
            xml = raw.decode('utf-8-sig')
            form = native_form_reader.bundle(native)
            refs,types = xml_references(xml) if aliases or style_replacements else (set(),set())
            if aliases:
                existing = type_ids(form)
                matched = {old:new for alias,(old,new) in aliases.items() if old in existing and alias in types}
                if matched:
                    type_proofs[key] = dict(owner_id=oid,path=target_layout,types=matched)
            if replacements:
                root,scopes = xml_namespaces.parse(xml)
                paths = path_retargets(root,form,replacements)
                tables,table_pairs = dynamic_table_retargets(root,scopes,form,replacements)
                styles = {}
                if style_replacements:
                    style_names = replacement_names(refs,style_items=True)
                    native_ids = atoms(form)
                    styles = {old:new for old,(new,name) in style_replacements.items()
                              if old in native_ids and name in style_names}
                if paths or tables or styles:
                    pairs = {old:new for _,links in paths.values() for old,new in links.items()}
                    proof = dict(owner_id=oid,path=target_layout,references={**pairs,**table_pairs,**styles})
                    if styles:proof['style_items']=styles
                    for name,(main,links) in paths.items():
                        if main=='1':
                            if 'main_attribute' in proof:
                                raise ValueError('Multiple main attributes in managed form: '+key)
                            proof['main_attribute'] = name
                        else:
                            proof.setdefault('attribute_paths',{})[name] = links
                    if tables:
                        proof['dynamic_tables'] = tables
                    path_proofs[key] = proof
            if key in type_proofs or key in path_proofs:
                if module_edit:
                    names.discard(module)
                    for proofs in (type_proofs,path_proofs):
                        if key in proofs:
                            proofs[key]['module_path'] = target_module
                if moved:
                    continue
                files[layout] = oid,raw
                files.update((name,(oid,frozen_bytes(frozen,name,data['files'][name])))
                             for name in names-{layout})
    return type_proofs,path_proofs,files


def retarget_pairs(types,paths,key):
    type_ids=types.get(key,{}).get('types',{})
    references=paths.get(key,{}).get('references',{})
    if any(type_ids[value]!=references[value] for value in type_ids.keys()&references.keys()):
        raise ValueError('Conflicting managed form replacement identities: '+key)
    return type_ids|references


def verify_retargets(types,paths,before,after,files):
    import native_form_reader
    from compiled_dependencies import UUID_BYTES
    from compiled_graph import atoms
    from native_metadata import val
    from partial_structure import verify_type_retarget

    for key in types.keys()|paths.keys():
        original = native_form_reader.bundle(before[key])
        compiled = native_form_reader.bundle(after[key])
        if key in types:
            verify_type_retarget(key,types[key]['types'],original,compiled)
        proof = paths.get(key,{})
        attributes = dict.fromkeys(proof.get('attribute_paths',{}),'0')
        if 'main_attribute' in proof:
            attributes[proof['main_attribute']] = '1'
        if attributes:
            pairs = {**types.get(key,{}).get('types',{}),**proof['references']}
            encoded = {old.encode('ascii'):new.encode('ascii') for old,new in pairs.items()}
            def replace(part):
                return UUID_BYTES.sub(lambda match:encoded.get(match[0].lower(),match[0]),part.encode('utf-8')).decode('utf-8')
            expected = {name:{tuple(replace(part) for part in chain) for chain in chains}
                        for name,chains in attribute_chains(original,attributes).items()}
            if expected.keys()!=attributes.keys() or not all(expected.values()) or attribute_chains(compiled,attributes)!=expected:
                raise ValueError('Compiled form did not bind its replacement DataPath: '+key)
        if 'dynamic_tables' in proof:
            selected = proof['dynamic_tables']
            tables = native_form_reader.dynamic_list_tables(original)
            expected = {name:(main,proof['references'][oid] if selected.get(name)==oid else oid)
                        for name,(main,oid) in tables.items()}
            if expected != native_form_reader.dynamic_list_tables(compiled):
                raise ValueError('Compiled form did not bind its replacement dynamic list MainTable: '+key)
        if styles:=proof.get('style_items'):
            updated=atoms(compiled)
            if not styles.keys()<=atoms(original) or styles.keys()&updated or not set(styles.values())<=updated:
                raise ValueError('Compiled form did not bind its replacement StyleItem: '+key)
        module = proof.get('module_path') or types.get(key,{}).get('module_path')
        if module:
            if not xml_compare.file_equal(module,files[module],val(compiled[2]).encode('utf-8')):
                raise ValueError('Compiled rebinding differs from the submitted form module: '+module)
        elif val(original[2]) != val(compiled[2]):
            raise ValueError('Rebinding changed the managed form module: '+key)


def file_rows(data,paths):
    """Extend ownership only for BSL inside an already represented form."""
    rows=dict(data['files']);added=set(paths)-rows.keys()
    if added:
        allowed=modules(data)
        for name in added:
            relative_path(name)
            if name not in allowed:raise ValueError('New partial files require explicit creation support: '+name)
            rows[name]=dict(owner_ids=[allowed[name][0]])
    return rows


def unmaterialized_modules(data,paths,*,excluded=()):
    """A visible form with an absent known BSL is incomplete, not a deletion."""
    result=[];excluded=set(excluded)
    for name,(oid,_) in modules(data).items():
        if oid in excluded:continue
        definition=data['objects'][oid]['definition']
        layout=str(PurePosixPath(name).parents[1]/'Form.xml')
        if name in data['files'] and name not in paths and layout in paths and (definition is None or definition['path'] in paths):
            result.append(name)
    return sorted(result)


def apply_submission(data,submitted):
    """Extend the frozen file map; native object/stream inventories stay fixed."""
    rows=file_rows(data,submitted);allowed=None
    for name,row in submitted.items():
        if row['owner_ids']!=rows[name]['owner_ids']:raise ValueError('Submitted partial file ownership changed: '+name)
        if name not in data['files']:
            if allowed is None:allowed=modules(data)
            _,key=allowed[name]
            data['files'][name]=copy.deepcopy(row)
            data['entries'][key]['outputs'].append(name)


def omitted_modules(cf,data,expected,found):
    """Prove absent module files against stock-compiled form bodies."""
    missing=set(expected)-set(found)
    if not missing:return set()
    allowed=modules(data);candidates=missing & allowed.keys()
    if candidates:
        image=cf_records.read_records(cf,{allowed[name][1] for name in candidates})
        for name in candidates:
            module=export_coverage._form_module(image[allowed[name][1]]).encode('utf-8')
            if not xml_compare.file_equal(name,expected[name],module):
                raise ValueError('Compiled partial owner differs from whole target file: '+name)
    return candidates


def restore_empty_files(cf,current,reference,received,submitted,pending,source):
    """Keep explicit empty files across an exporter that omits empty modules."""
    allowed=modules(current);previous=modules(reference);expected={};rows={}
    destinations={value:name for name,value in allowed.items()}
    for old,owner in previous.items():
        name=destinations.get(owner)
        if name is None or name in current['files'] or old not in reference['files']:continue
        edited=next((path for path in (name,old) if submitted.get(path,{}).get('owner_ids')==[owner[0]]),None)
        if edited is None:
            row=reference['files'][old]
            path=source/'xml'/old
        else:
            row=submitted[edited]
            path=pending/'submitted'/edited
        if (not path.is_file() or path.is_symlink() or path.stat().st_size!=row['bytes']
                or repository_cache.digest(path.read_bytes())!=row['sha256']):
            raise ValueError('Missing or changed empty module representation: '+name)
        raw=path.read_bytes()
        if edited is None and not xml_compare.file_equal(name,raw,b''):
            # An unselected server change may clear a previously nonempty
            # module. Prove the omission against its native slot; do not
            # resurrect the old source text in the new baseline.
            omitted_modules(cf,current,{name:b''},set())
            continue
        expected[name]=raw;rows[name]=row
    verified=omitted_modules(cf,current,expected,set())
    for name in verified:
        oid,key=allowed[name]
        entry=current['entries'][key]
        if entry['status']!='supported' or entry['owner_id']!=oid:
            raise ValueError('Compiler failed to represent form body for omitted module')
        path=received/name
        if path.exists():raise ValueError('Unreported compiler module file: '+name)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(expected[name])
        row=rows[name]
        current['files'][name]=copy.deepcopy(row);entry['outputs'].append(name)
