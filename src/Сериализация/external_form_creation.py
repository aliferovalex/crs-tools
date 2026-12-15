"""Compile managed form changes under external data source owners."""
from frozen_inputs import frozen_bytes
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree as ET

import bootstrap_context
import compiled_graph
import compiled_image
import configuration_export as export
import metadata_context
import native_collections
import native_form_roles
import native_metadata as native
import native_streams
import object_resources
import repository_cache
import xml_compare
import xml_metadata_references
import xml_namespaces


OWNERS = frozenset(('Table', 'Cube', 'DimensionTable'))
DEFAULT_FORM_FIELDS = frozenset(('DefaultObjectForm', 'DefaultRecordForm', 'DefaultListForm', 'DefaultChoiceForm'))
EXTERNAL_OWNER_PATHS = {
    ('ExternalDataSources', 'Tables'): ('ExternalDataSource', 'Table'),
    ('ExternalDataSources', 'Cubes'): ('ExternalDataSource', 'Cube'),
    ('ExternalDataSources', 'Cubes', 'DimensionTables'): ('ExternalDataSource', 'Cube', 'DimensionTable'),
}
# Positions in the common metadata tuple read by the stock header overlay.
HEADER_PROPERTIES = {'Name': 2, 'Synonym': 3, 'Comment': 4}
TASK_PROPERTIES = {
    'UseStandardCommands': 'true', 'NumberType': 'String', 'NumberLength': '9',
    'NumberAllowedLength': 'Variable', 'CheckUnique': 'true', 'Autonumbering': 'true',
    'TaskNumberAutoPrefix': 'DontUse', 'DescriptionLength': '25',
    'DefaultPresentation': 'AsDescription', 'EditType': 'InDialog',
    'SearchStringModeOnInputByString': 'Begin', 'FullTextSearchOnInputByString': 'DontUse',
    'ChoiceDataGetModeOnInputByString': 'Directly', 'CreateOnInput': 'DontUse',
    'ChoiceHistoryOnInput': 'Auto', 'IncludeHelpInContents': 'false',
    'DataLockControlMode': 'Managed', 'FullTextSearch': 'Use', 'DataHistory': 'DontUse',
    'UpdateDataHistoryImmediatelyAfterWrite': 'false',
    'ExecuteAfterWriteDataHistoryVersionProcessing': 'false',
}


def select(plan, source, target):
    """Select new managed forms with an existing owner at the same path."""
    forms = {}
    for oid in plan['new_ids']:
        row = target[oid]
        parent = row['parent_id']
        prior = source.get(parent)
        if (row['kind'] == 'Form' and prior and prior['kind'] in OWNERS
                and prior['path'] == target[parent]['path']
                and row['node'].findtext(export.Q+'Properties/'+export.Q+'FormType') == 'Managed'):
            forms[oid] = parent
    owners = set(forms.values())
    removed = {oid for oid in plan['removed_ids']
               if source[oid]['kind'] == 'Form' and source[oid]['parent_id'] in owners}
    return forms, removed


def task_inputs(root_id, root_body, platform, form, files, records, objects, work, *, include_extension=False):
    """Supply an isolated owner with the same native envelope as an external form."""
    context = dict(root_id=root_id, objects={root_id: {}})
    _, inputs = bootstrap_context.root_context_inputs(context,root_body,platform,{},with_dependencies=False,
                                                       include_extension=include_extension)
    name = 'CRSFormCompilerTask_'+form['id'].replace('-', '')
    task_id = str(uuid4())
    root = ET.fromstring(inputs['Configuration.xml'])
    root_children = root[0].find(export.Q+'ChildObjects')
    declaration = ET.Element(export.Q+'MetaDataObject', version=root.get('version'))
    task = ET.SubElement(declaration, export.Q+'Task', uuid=task_id)
    internal = ET.SubElement(task, export.Q+'InternalInfo')
    for category in ('Object', 'Ref', 'Selection', 'List', 'Manager'):
        generated = ET.SubElement(internal, compiled_graph.XR+'GeneratedType',
                                   name='Task'+category+'.'+name, category=category)
        for field in ('TypeId', 'ValueId'):
            ET.SubElement(generated, compiled_graph.XR+field).text = str(uuid4())
    properties = ET.SubElement(task, export.Q+'Properties')
    for key, value in {'Name': name, **TASK_PROPERTIES}.items():
        ET.SubElement(properties, export.Q+key).text = value
    children = ET.SubElement(task, export.Q+'ChildObjects')
    ET.SubElement(children, export.Q+'Form').text = form['name']
    folder = 'Tasks/'+name
    inputs[folder+'.xml'] = ET.tostring(declaration, encoding='utf-8')
    target = folder+'/Forms/'+form['name']
    prefix = form['path'].removesuffix('.xml')
    for path in form['files']:
        inputs[target+path.removeprefix(prefix)] = files[path]
    with_dependencies = any(
        any(xml_metadata_references.read(inputs[path].decode('utf-8-sig')))
        for path in (target+'.xml', target+'/Ext/Form.xml') if path in inputs)
    if with_dependencies:
        children = records[root_id]['node'].find(export.Q+'ChildObjects')
        if children is not None:
            root_children.extend(deepcopy(list(children)))
    ET.SubElement(root_children, export.Q+'Task').text = name
    inputs['Configuration.xml'] = ET.tostring(root, encoding='utf-8')
    if not with_dependencies:
        return inputs
    scope = dependency_context(records, objects, form['id'], task_id, name, folder, target)
    result, _ = bootstrap_context.build(
        scope, work, set(), inputs, owners={form['id']}, available_files=files,
        project_subsystems=True, platform=platform)
    return result


def dependency_context(records, objects, form, task, name, folder, path):
    """Use the ordinary metadata closure with the compiler-side form location."""
    import metadata_identifiers

    def definition(kind, name, path):
        return dict(kind=kind, name=name, path=path)

    def descriptor(parent, class_id, definition):
        return dict(parent_id=parent, class_id=class_id, definition=definition)

    data=bootstrap_context.complete_context(records,objects)
    data['objects'][task]=descriptor(data['root_id'],metadata_identifiers.class_id('Task'),
                                     definition('Task',name,folder+'.xml'))
    data['objects'][form]=descriptor(task,metadata_identifiers.class_id('TaskForm'),
                                     definition('Form',records[form]['name'],path+'.xml'))
    return data


def compile_form(compiler, root, root_body, platform, form, files, target, objects, *,
                 compile_layout=True, include_extension=False):
    import cf_records
    from export_snapshot import write_files

    oid = form['id']
    directory = compiler.work/('new-form-'+oid)
    cf = directory.with_suffix('.cf')
    required = {oid, oid+'.0'} if compile_layout else {oid}
    if not compile_layout:
        prefix = form['path'].removesuffix('.xml')+'/Ext/'
        form = dict(form, files=[path for path in form['files'] if path not in {prefix+'Form.xml', prefix+'Form/Module.bsl'}])
    inputs = task_inputs(root,root_body,platform,form,files,target,objects,compiler.work,
                         include_extension=include_extension)
    write_files(directory, inputs, exclusive=True)
    compiler.execute('cf', 'bootstrap', directory, cf, '--platform', platform, '--base-free')
    with cf_records.open_compiler_image(cf) as compiled:
        keys = {key for key in compiled if key == oid or key.startswith(oid+'.')}
        allowed = {oid+suffix for suffix in native_streams.routes('Form')}
        if not required <= keys or keys-{oid}-allowed:
            raise ValueError('Unexpected compiler records for a new external form: '+form['path'])
        body = native.Parser(compiled[oid].decode('utf-8-sig')).documents()
        compiled_graph.common_identity(body, oid, form['name'])
        versions = repository_cache.versions(compiled['versions'])
        if keys-versions.keys():
            raise ValueError('Compiler omitted a new external form version: '+form['path'])
        return ({key: compiled[key] for key in keys}, {key: versions[key] for key in keys})


def compile_existing_layouts(compiler, root, root_body, platform, routes, files, records, objects):
    """Reuse the external owner's compiler envelope for layout-only edits."""
    updates = {}
    versions = {}
    for key, route in routes.items():
        oid = route['owner_id']
        form = records[oid]
        if key != oid+'.0' or records[form['parent_id']]['kind'] not in OWNERS:
            raise ValueError('Expected an existing managed external source form layout')
        selected = dict(form,files=[form['path'],*route['paths']])
        compiled, built = compile_form(compiler,root,root_body,platform,selected,files,records,objects)
        updates[key],versions[key] = compiled[key],built[key]
    return updates,versions


def existing_layout_routes(data, files, keys):
    routes = {}
    for key in keys:
        entry = data['entries'].get(key)
        if entry is None:
            continue
        owner = entry['owner_id']
        row = data['objects'][owner]
        definition = row.get('definition')
        parent = data['objects'].get(row['parent_id'],{}).get('definition')
        if key == owner+'.0' and definition and definition['kind']=='Form' and parent and parent['kind'] in OWNERS:
            layout = definition['path'].removesuffix('.xml')+'/Ext/Form.xml'
            if layout in files:
                paths = tuple(name for name in (layout,layout.removesuffix('.xml')+'/Module.bsl') if name in files)
                routes[key] = dict(owner_id=owner,paths=paths)
    return routes


def compile_context_layouts(compiler, data, root_body, platform, routes, files):
    records = object_resources.xml_records(files)
    for oid,row in records.items():
        provider = data['objects'][oid]
        row.update(name=row['node'].findtext(export.Q+'Properties/'+export.Q+'Name'),parent_id=provider['parent_id'],
                   _class_id=provider['class_id'],files=[])
    return compile_existing_layouts(compiler,data['root_id'],root_body,platform,routes,files,records,{})


def version_bytes(versions):
    a = native.atom
    return native.text_bytes([[a(1), a(len(versions)), *(
        atom for key, version in sorted(versions.items()) for atom in (a(key, True), a(version))
    )]])


def compile_projection(compiler, before, platform, root, source, target, files, objects, forms, removed, *,
                       supplied_form_ids=(), default_rebindings=None, owner_headers=None):
    image = compiled_image.ImageEdits(before)
    versions = repository_cache.versions(before['versions'])
    classes = {oid: export.class_id(target[oid], target) for oid in forms}
    for oid in sorted(forms):
        records, built_versions = compile_form(compiler, root, before[root], platform, target[oid], files, target, objects,
                                              compile_layout=oid not in supplied_form_ids)
        if records.keys() & (image.keys() | versions.keys()):
            raise ValueError('New external form collides with existing records: '+oid)
        for key, raw in records.items():
            image[key] = raw
        versions.update(built_versions)
    positions = export.positions(target)
    retired_parents = {source[oid]['parent_id'] for oid in removed}
    for parent in sorted(set(forms.values())|retired_parents):
        members = {oid for oid, row in target.items() if row['parent_id'] == parent and row['kind'] == 'Form'}
        selected = {oid: cls for oid, cls in classes.items() if forms[oid] == parent}
        retired_classes = {export.class_id(source[oid],source) for oid in removed if source[oid]['parent_id']==parent}
        cls, = set(selected.values())|retired_classes
        expected = dict(metadata_context.children(objects[parent][0]))
        admitted = members & ((expected.keys()-removed) | selected.keys())
        image[parent] = native_collections.replace_members(
            before[parent], parent, source[parent]['kind'], platform, expected,
            {cls: sorted(admitted, key=positions.__getitem__)}, selected)
        if default_rebindings and parent in default_rebindings:
            image[parent] = native_form_roles.rebind_default_forms(
                image[parent],source[parent]['kind'],parent,default_rebindings[parent])
        versions[parent] = str(uuid4())
    if owner_headers:
        patched,built = overlay_complete_headers(compiler,platform,before,files,owner_headers,
                                                  projected=image,versions=versions)
        for owner,body in patched.items():
            image[owner] = body
        versions.update(built)
    for oid in sorted(removed):
        for key in (oid, *native_streams.select(objects[oid][0], before)):
            if key not in image or key not in versions:
                raise ValueError('Missing record for a replaced external form: '+key)
            image.discard(key)
            del versions[key]
    image['versions'] = version_bytes(versions)
    return image


def owner_xml(raw, *, rename=False, retained_defaults=()):
    """Compare registrations and the supported header fields independently."""
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    owner = root[0]
    children = owner.find(export.Q+'ChildObjects')
    names = []
    if children is not None:
        names = [child.text for child in children.findall(export.Q+'Form')]
        children[:] = [child for child in children if child.tag != export.Q+'Form']
    properties = owner.find(export.Q+'Properties')
    for name in retained_defaults:
        properties.remove(properties.find(export.Q+name))
    values = {}
    for name in HEADER_PROPERTIES:
        if name == 'Name' and not rename:
            continue
        nodes = properties.findall(export.Q+name)
        if len(nodes) > 1:
            raise ValueError('Duplicate external owner header property: '+name)
        if not nodes:
            continue
        node, = nodes
        if name == 'Synonym':
            q = '{'+xml_namespaces.CORE+'}'
            values[name] = [[item.findtext(q+'lang'), item.findtext(q+'content') or '']
                            for item in node.findall(q+'item')]
        else:
            values[name] = node.text or ''
        properties.remove(node)
    return xml_namespaces.render(root, text, scopes).encode(), names, values


def default_form_names(path, raw, *, include_empty=False):
    """Resolve typed default form references against the full external owner path."""
    parts = path.split('/')
    owners = EXTERNAL_OWNER_PATHS.get(tuple(parts[::2]))
    if owners is None or len(parts) != len(owners)*2 or not parts[-1].endswith('.xml'):
        return {}
    parts[-1] = parts[-1].removesuffix('.xml')
    prefix = '.'.join(f'{kind}.{name}' for kind,name in zip(owners,parts[1::2]))+'.Form.'
    kind = owners[-1]
    properties = ET.fromstring(raw).find(f'{export.Q}{kind}/{export.Q}Properties')
    if properties is None or properties.findtext(export.Q+'Name') != parts[-1]:
        return {}
    selectors = {}
    for rule in xml_metadata_references.schema()['classes'][kind]:
        field_path = rule['path']
        if rule['kind'] != 'MDObjectRef' or len(field_path) != 2 or field_path[0] != export.Q+'Properties':
            continue
        name = field_path[1].removeprefix(export.Q)
        if name not in DEFAULT_FORM_FIELDS:
            continue
        nodes = properties.findall(export.Q+name)
        if len(nodes) != 1:
            continue
        node, = nodes
        value = node.text or ''
        if node.attrib or len(node):
            continue
        if not value and include_empty:
            selectors[name] = None
        if not value.startswith(prefix):
            continue
        form = value.removeprefix(prefix)
        if form and '.' not in form:
            selectors[name] = form
    return selectors


def default_assignment_changes(path, original, desired, *, allow_form_changes=False):
    """Select explicit role changes and supported owner header edits."""
    prior, target = (default_form_names(path,raw,include_empty=True) for raw in (original,desired))
    changes = {role:[prior[role],target[role]] for role in prior.keys()&target.keys()
               if prior[role]!=target[role]}
    if not changes:
        return {}
    left,names,header = owner_xml(original,retained_defaults=changes)
    right,target_names,target_header = owner_xml(desired,retained_defaults=changes)
    if ((names!=target_names and not allow_form_changes) or header.keys()!=target_header.keys()
            or not xml_compare.file_equal(path,left,right)):
        return {}
    properties={name:value for name,value in target_header.items() if value!=header[name]}
    return dict(assignments=changes,properties=properties)


def resolve_default_assignments(objects, owner, kind, changes, *, target=None):
    import metadata_identifiers
    import native_form_profiles

    cls = metadata_identifiers.class_id(native_form_profiles.form_kind(kind))
    def named_forms(rows):
        names = {None:native.ZERO}
        for oid,row in rows.items():
            if row['parent_id']!=owner or row['class_id']!=cls:
                continue
            definition = row.get('definition') or {}
            name = definition.get('name') or row.get('name')
            if not name or name in names:
                raise ValueError('Cannot prove unique external form name for owner: '+owner)
            names[name] = oid
        return names

    before = named_forms(objects)
    after = before if target is None else named_forms(target)
    if any(old not in before or new not in after for old,new in changes.values()):
        raise ValueError('External default form falls outside its verified owner: '+owner)
    return {role:(before[old],after[new]) for role,(old,new) in changes.items()}


def compare_owner_xml(path, original, desired, form_names, *, projected=False):
    aliases = form_names or {}
    old_refs, new_refs = (default_form_names(path, raw) for raw in (original, desired))
    retained = {name for name,form in old_refs.items() if new_refs.get(name) == aliases.get(form, form)}
    before, _, old = owner_xml(original, retained_defaults=retained)
    after, names, current = owner_xml(desired, retained_defaults=retained)
    equal = old_refs.keys() == new_refs.keys() == retained and (projected or xml_compare.file_equal(path, before, after))
    return equal, names, old, current


def relocation_properties(data, frozen, structure, oid, relocation):
    """Bind the submitted files of a renamed form to its original records."""
    plan = structure['plan']
    files = structure['files']
    old, new = (relocation[key]['path'] for key in ('before', 'after'))
    assets = {plan['renamed_paths'].get(path, path): row['sha256']
              for path, row in data['files'].items() if path != old and oid in row['owner_ids']}
    submitted = {path for path, row in plan['submitted_files'].items() if path != new and oid in row['owner_ids']}
    changes = {path for path in submitted if repository_cache.digest(files[path]) != assets.get(path)}
    old_layout = old.removesuffix('.xml')+'/Ext/Form.xml'
    new_layout = new.removesuffix('.xml')+'/Ext/Form.xml'
    old_module = old_layout.removesuffix('.xml')+'/Module.bsl'
    new_module = new_layout.removesuffix('.xml')+'/Module.bsl'
    paths = {new_layout: old_layout, new_module: old_module}
    help_files = changes-paths.keys()
    help_stream = relocated_help_stream(data, oid, old, new, submitted, help_files,
        plan.get('resource_lifecycle', {})) if help_files else None
    if help_files and help_stream is None:
        return None
    omissions = set(help_stream['omitted_paths']) if help_stream else set()
    if assets.keys()-submitted-omissions:
        return None
    stream = None
    key = oid+'.0'
    form_files = changes & paths.keys()
    if key in plan.get('form_type_retargets', {}) or key in plan.get('form_path_retargets', {}):
        form_files.add(new_layout)
    if form_files:
        entry = data['entries'].get(key)
        if (new_layout not in submitted or not entry or entry['owner_id'] != oid or entry['status'] != 'supported'
                or old_layout not in entry['outputs'] or set(entry['outputs'])-{old_layout,old_module}):
            return None
        stream = dict(key=key, owner_id=oid, kind='Form', path=old_layout, module=old_module,
                      paths=paths, edited_paths=sorted(form_files))
    before_xml = frozen_bytes(frozen, old, data['files'][old])
    properties = renamed_form_header(before_xml, files[new], new)
    if properties is None:
        return None
    return dict(path=new, properties=properties, stream=stream, help=help_stream)


def renamed_form_header(original, desired, path):
    before, _, old_header = owner_xml(original, rename=True)
    after, _, new_header = owner_xml(desired, rename=True)
    if (ET.fromstring(desired)[0].findtext(export.Q+'Properties/'+export.Q+'FormType') != 'Managed'
            or not xml_compare.file_equal(path, before, after) or old_header.keys() != new_header.keys()):
        return None
    return {name: value for name, value in new_header.items() if old_header[name] != value}


def complete_form_moves(relocated, source, target, original, files):
    """Select relocated managed forms with an editable header and layout stream."""
    result = {}
    for oid in relocated:
        prior, row = source[oid], target[oid]
        parent = row['parent_id']
        if row['kind'] != 'Form' or parent != prior['parent_id'] or source[parent]['kind'] not in OWNERS:
            continue
        path = row['path']
        aliases = export.relocated_files(prior, row)
        layout = path.removesuffix('.xml')+'/Ext/Form.xml'
        module = layout.removesuffix('.xml')+'/Module.bsl'
        target_paths = set(row['files'])
        changed = (aliases.keys() ^ target_paths) - {path}
        changed.update(name for name in (aliases.keys() & target_paths) - {path}
                       if not export.file_equal(name,original,files,before_name=aliases[name]))
        if changed-{layout,module} or (changed and (layout not in aliases or layout not in files)):
            continue
        properties = renamed_form_header(original[prior['path']], files[path], path)
        if properties and 'Name' in properties:
            layout_route = None
            if changed:
                layout_route = dict(path=layout, module=module, original=aliases[layout])
            result[oid] = dict(path=path, properties=properties, stream=layout_route)
    return result


def complete_move_owners(moves, relocated, new, removed, source, target, original, files):
    """Select owners whose only changes are form registrations and supported header values."""
    parents = {}
    for oid in moves:
        parents.setdefault(target[oid]['parent_id'], {})[source[oid]['name']] = target[oid]['name']
    structural = {target[oid]['parent_id'] for oid in new} | {
        source[oid]['parent_id'] for oid in set(removed) | (relocated - moves.keys())}
    result = {}
    for oid in parents.keys() - structural:
        path = target[oid]['path']
        if path != source[oid]['path']:
            continue
        equal, _, old, desired = compare_owner_xml(path, original[path], files[path], parents[oid])
        if equal and old.keys() == desired.keys():
            result[oid] = dict(path=path, properties={name:value for name,value in desired.items() if old[name]!=value})
    return result


def compile_moved_layouts(compiler, platform, moves, original, files, source_data, target_data):
    from partial_form_files import compile_opaque_forms

    routes={}
    targets={}
    for oid,row in moves.items():
        stream=row['stream']
        if stream is None:
            continue
        path=stream['original']
        module=path.removesuffix('.xml')+'/Module.bsl'
        routes[oid+'.0']=dict(owner_id=oid,kind='Form',path=path,module=module)
        targets.update({path:files[stream['path']],module:files.get(stream['module'],b'')})
    if not routes:
        return {}, {}
    work=compiler.work/'relocated-complete-form-layouts'
    work.mkdir()
    streams=compile_opaque_forms(compiler,compiler.base,work,platform,source_data,compiler.work,routes,targets,
        final_data=target_data,final_files=files,source_files=original)
    versions=repository_cache.versions(streams.pop('versions'))
    return streams,{key:versions[key] for key in streams}


def relocated_help_stream(data, oid, old, new, submitted, changes, lifecycle):
    import opaque_help

    old_prefix = old.removesuffix('.xml')+'/Ext/Help'
    new_prefix = new.removesuffix('.xml')+'/Ext/Help'
    key, route = opaque_help.canonical_route(oid, 'Form', old.split('/')[-1][:-4], old_prefix+'.xml')
    entry = data['entries'].get(key)
    target_route = dict(route, path=new_prefix+'.xml')
    if target_route['path'] not in submitted or any(not object_resources.matches(target_route, path) for path in changes):
        return None
    expected_route = {name: target_route[name] for name in ('owner_id', 'kind', 'codec', 'path')}
    removal = lifecycle.get('removed_streams', {}).get(key)
    if removal is not None and (not entry or removal != expected_route):
        return None
    if entry is None:
        if lifecycle.get('new_streams', {}).get(key) != expected_route:
            return None
    elif (entry['owner_id'] != oid or entry['status'] != 'supported' or route['path'] not in entry['outputs']
            or any(not object_resources.matches(route, path) for path in entry['outputs'])):
        return None
    paths = {path:old_prefix+path[len(new_prefix):] for path in submitted if object_resources.matches(target_route, path)}
    omitted = []
    if removal is not None:
        omitted = sorted(new_prefix+path[len(old_prefix):] for path in entry['outputs'] if path!=route['path'])
    return dict(key=key, route=route, paths=paths, edited_paths=sorted(changes),
                removed=removal is not None, omitted_paths=omitted)


def partial_plan(data, frozen, structure, *, supplied_forms=(), supplied_removals=(), projected_owners=()):
    """Prove a partial change of external form registrations."""
    from external_native_donor import default_form_rebindings
    plan = structure['plan']
    prior = data['objects']
    target = structure['data']['objects']
    eligible = {oid for oid in plan['owner_ids'] if (prior[oid]['definition'] or {}).get('kind') in OWNERS}
    new = {oid for oid in plan['new_ids'] if oid not in supplied_forms and target[oid]['parent_id'] in eligible}
    removed = {oid for oid in plan['removed_ids'] if oid not in supplied_removals and prior[oid]['parent_id'] in eligible}
    renamed = {oid: row for oid, row in plan.get('relocated_objects', {}).items()
               if oid not in supplied_forms
               and (prior[oid]['parent_id'] in eligible or target[oid]['parent_id'] in eligible)}
    explicit = plan.get('external_default_assignments',{})
    owners = ({target[oid]['parent_id'] for oid in new | renamed.keys()}
              | {prior[oid]['parent_id'] for oid in removed} | explicit.keys())
    if not owners or not owners <= eligible:
        return {}
    if any(target[oid]['definition'] != prior[oid]['definition'] for oid in owners):
        return {}
    if any((rows[oid]['definition'] or {}).get('kind') != 'Form' or rows[oid]['parent_id'] not in owners
           for keys, rows in ((new | renamed.keys(), target), (removed, prior)) for oid in keys):
        return {}
    if any(target[oid]['parent_id'] != prior[oid]['parent_id'] for oid in renamed):
        return {}
    files = structure['files']
    rebindings = default_form_rebindings(prior,target,files,new,removed)
    for oid in new:
        row = target[oid]['definition']
        if ET.fromstring(files[row['path']])[0].findtext(export.Q+'Properties/'+export.Q+'FormType') != 'Managed':
            return {}
    relocations = {}
    form_names = {}
    for oid, row in renamed.items():
        patch = relocation_properties(data, frozen, structure, oid, row)
        if patch is None:
            return {}
        relocations[oid] = patch
        if 'Name' in patch['properties']:
            form_names.setdefault(target[oid]['parent_id'], {})[row['before']['name']] = row['after']['name']
    projections = {}
    for owner in sorted(owners):
        path = prior[owner]['definition']['path']
        kind = prior[owner]['definition']['kind']
        source = frozen_bytes(frozen, path, data['files'][path])
        if owner in explicit:
            edit = default_assignment_changes(path,source,files[path])
            if explicit[owner]!=edit:
                raise ValueError('External default form plan differs from the submitted owner: '+owner)
            expected = {oid:row['class_id'] for oid,row in prior.items() if row['parent_id']==owner}
            projections[owner] = dict(expected=expected,orders={},additions={},kind=kind,path=path,
                properties=edit['properties'],moved={},
                default_rebindings=resolve_default_assignments(prior,owner,kind,edit['assignments']))
            continue
        role_changes = rebindings.get(owner,{})
        edit = default_assignment_changes(path,source,files[path],allow_form_changes=True)
        if edit:
            _, names, _ = owner_xml(files[path])
            properties = edit['properties']
            role_changes = role_changes|resolve_default_assignments(prior,owner,kind,edit['assignments'],target=target)
        else:
            equal, names, old_header, new_header = compare_owner_xml(path, source, files[path], form_names.get(owner),
                                                                     projected=owner in projected_owners)
            if not equal or old_header.keys()!=new_header.keys():
                return {}
            properties = {name: value for name, value in new_header.items() if old_header[name] != value}
        members = {row['definition']['name']: oid for oid, row in target.items() if row['parent_id'] == owner
                   and (row['definition'] or {}).get('kind') == 'Form'}
        additions = {oid: target[oid]['class_id'] for oid in new.intersection(members.values())}
        retired_classes = {prior[oid]['class_id'] for oid in removed if prior[oid]['parent_id'] == owner}
        moved = {oid: relocations[oid] for oid in renamed.keys() & set(members.values())}
        cls, = set(additions.values()) | retired_classes | {target[oid]['class_id'] for oid in moved}
        if len(names) != len(members) or set(names) != members.keys():
            raise ValueError('External form registrations differ from the partial target inventory: '+path)
        expected = {oid: row['class_id'] for oid, row in prior.items() if row['parent_id'] == owner}
        projections[owner] = dict(expected=expected, orders={cls: [members[name] for name in names]},
                                  additions=additions, kind=kind,
                                  path=path, properties=properties, moved=moved,
                                  default_rebindings=role_changes)
    return projections


def partial_group(raw, owner, platform, rule, *, registered=None):
    grouped = registered if registered is not None else native_collections.replace_members(
        raw,owner,rule['kind'],platform,rule['expected'],rule['orders'],rule['additions'])
    if rule['default_rebindings']:
        return native_form_roles.rebind_default_forms(grouped,rule['kind'],owner,rule['default_rebindings'])
    return grouped


def header_value(name, node):
    def quoted(value):
        if not isinstance(value, native.Atom) or not value.quoted:
            raise ValueError('Invalid native external owner header text')
        return native.val(value).replace('\r\n', '\n').replace('\r', '\n')

    if name != 'Synonym':
        return quoted(node)
    if not isinstance(node, list) or not node or not isinstance(node[0], native.Atom) or node[0].quoted:
        raise ValueError('Invalid native external owner synonyms')
    if len(node) % 2 != 1 or native.val(node[0]) != str((len(node)-1)//2):
        raise ValueError('Invalid native external owner synonym count')
    return [[quoted(lang), quoted(text)] for lang, text in zip(node[1::2], node[2::2])]


def bind_owner_patch(projected, compiled, owner, changes):
    """Take only the selected compiler-written header values."""
    if not changes:
        if projected != compiled:
            raise ValueError('External form registrations changed other native owner bytes: '+owner)
        return projected
    before = projected.decode('utf-8-sig')
    after = compiled.decode('utf-8-sig')
    source = compiled_graph.common_identity(native.Parser(before).documents(), owner)
    target = compiled_graph.common_identity(native.Parser(after).documents(), owner)
    restore = []
    selected = []
    for name, slot in HEADER_PROPERTIES.items():
        old, new = source[slot], target[slot]
        expected = changes[name] if name in changes else header_value(name, old)
        if header_value(name, new) != expected:
            raise ValueError('Compiled external owner header differs from the intended '+name+': '+owner)
        restore.append((new.start, new.end, before[old.start:old.end]))
        if name in changes:
            selected.append((old.start, old.end, after[new.start:new.end]))
    if native_collections.splice(compiled, after, restore) != projected:
        raise ValueError('Compiler changed other native external owner bytes: '+owner)
    return native_collections.splice(projected, before, selected)


def overlay_headers(compiler, platform, fragment, files, settings):
    """Compile selected headers and prove that every other native byte survived."""
    import cf_records

    edits = {oid: ('--metadata-xml', oid+'.xml') for oid in settings}
    with TemporaryDirectory(prefix='external-owner-edits-',dir=compiler.work) as temporary:
        stage = Path(temporary)
        for oid, (_, name) in edits.items():
            (stage/name).write_bytes(files[settings[oid]['path']])
        base = stage/'projected.cf'
        compiled = stage/'compiled.cf'
        cf_records.write_fragment(base, fragment)
        if not compiler.overlay_records(stage, base, compiled, platform, edits):
            raise ValueError('Compiler cannot address every changed external owner')
        patched = cf_records.read_records(compiled, edits.keys() | {'versions'})
    built = repository_cache.versions(patched['versions'])
    return ({oid: bind_owner_patch(fragment[oid], patched[oid], oid, settings[oid]['properties']) for oid in edits},
            {oid: built[oid] for oid in edits})


def overlay_complete_headers(compiler, platform, source, files, settings, *, projected, versions):
    source_versions = repository_cache.versions(source['versions'])
    fragment = {key:projected[key] if key in projected else source[key] for key in settings.keys()|{'root','version'}}
    fragment['versions'] = repository_cache.version_bytes(
        {key:versions.get(key,source_versions[key]) for key in settings.keys()|{''}})
    return overlay_headers(compiler,platform,fragment,files,settings)


def form_moves(projection):
    return {oid: row for owner in projection.values() for oid, row in owner['moved'].items()}


def relocated_resources(moved, files):
    from partial_form_files import route_targets

    routes = {route['key']: route for row in moved.values() if (route := row['stream']) is not None}
    paths = {old: new for route in routes.values() for new, old in route['paths'].items()}
    return routes, route_targets(routes, files, paths)


def relocated_help(moved, files):
    helpers = [row['help'] for row in moved.values() if row['help'] is not None]
    routes = {row['key']: row['route'] for row in helpers}
    targets = {old: files[new] for row in helpers for new, old in row['paths'].items()}
    return routes, targets


def compile_partial(compiler, source, output, platform, structure, files, frozen, source_data, projection, *, registered,
                    final_root=None, supplied_form_ids=()):
    import cf_records

    data = structure['data']
    root = data['root_id']
    records = object_resources.xml_records(files)
    for oid, row in records.items():
        item = data['objects'][oid]
        definition = item['definition']
        if definition is not None:
            row['name'] = definition['name']
        row.update(parent_id=item['parent_id'], _class_id=item['class_id'], files=[])
    for path, row in structure['plan']['submitted_files'].items():
        for oid in set(row['owner_ids']) & records.keys():
            records[oid]['files'].append(path)
    for entry in data['entries'].values():
        owner = entry['owner_id']
        if owner in records and owner not in structure['plan']['new_ids']:
            records[owner]['files'].extend(path for path in entry['outputs'] if path in files)
    moved = form_moves(projection)
    updates = cf_records.read_records(source, {root, 'root', 'version', 'versions'} | projection.keys() | moved.keys())
    original_versions = repository_cache.versions(updates['versions'])
    versions = {key: original_versions[key] for key in moved.keys() | {''}}
    for owner, rule in projection.items():
        original = updates[owner]
        updates[owner] = partial_group(original,owner,platform,rule,registered=registered.get(owner))
        versions[owner] = original_versions[owner] if updates[owner] == original else str(uuid4())
        for oid in sorted(rule['additions']):
            compiled, built = compile_form(compiler, root, updates[root], platform, records[oid], files, records, {},
                                          compile_layout=oid not in supplied_form_ids)
            updates.update(compiled)
            versions.update(built)
    updates.pop(root)
    routes, targets = relocated_resources(moved, structure['files'])
    if routes:
        import partial_form_files

        work = compiler.work/'relocated-form-resources'
        work.mkdir()
        plan = structure['plan']
        retargets = {key: bindings for key in routes
                     if (bindings := partial_form_files.retarget_pairs(
                         plan.get('form_type_retargets',{}),plan.get('form_path_retargets',{}),key))}
        compiled_resources = partial_form_files.compile_opaque_forms(
            compiler,source,work,platform,source_data,frozen,routes,targets,final_data=data,
            final_root=final_root,final_files=files,retargets=retargets)
        built = repository_cache.versions(compiled_resources.pop('versions'))
        updates.update(compiled_resources)
        versions.update((key,built[key]) for key in compiled_resources)
    help_routes, help_targets = relocated_help(moved, structure['files'])
    if help_routes:
        import opaque_help

        work = compiler.work/'relocated-form-help'
        work.mkdir()
        removed = {row['help']['key'] for row in moved.values() if row['help'] and row['help']['removed']}
        compiled_help, names = opaque_help.compile_help(
            compiler,source,work,platform,source_data,frozen,help_targets,help_routes,removed=removed)
        if cf_records.root_identity(compiled_help.pop('root')) != cf_records.root_identity(updates['root']):
            raise ValueError('Relocated Help compiler changed configuration root')
        built = repository_cache.versions(compiled_help.pop('versions'))
        original_help = cf_records.read_records(source, help_routes.keys() & source_data['entries'].keys())
        updates.update(compiled_help)
        versions.update((key, original_versions[key] if compiled_help[key] == original_help.get(key) else built[name])
                        for key, name in names.items())
    updates['versions'] = version_bytes(versions)
    settings = {oid: row for oid, row in (projection | moved).items() if row['properties']}
    if settings:
        bodies, built = overlay_headers(compiler, platform, updates, structure['files'], settings)
        updates.update(bodies)
        versions.update(built)
        updates['versions'] = version_bytes(versions)
    cf_records.write_fragment(output, updates)
