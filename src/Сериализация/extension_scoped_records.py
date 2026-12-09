"""Compile complete records in a scoped CFE when base loading rejects them."""
from contextlib import contextmanager
import shutil
from xml.etree import ElementTree as ET

import chart_tabular_compile
import compiler_type_context
import configuration_export
import extension_adopted_type
import extension_image
import extension_lifecycle
import extension_member_types
import extension_properties
import extension_property_states
import ibcmd_backend
import native_collections
import object_resources
import partial_subsystem_content
import platform_profiles
import xml_namespaces


DECLARATION_OWNERS = extension_properties.DATA_XML_OWNERS | extension_lifecycle.FORM_OWNERS | extension_adopted_type.TYPE_OWNERS
RESOURCE_OWNERS={'CommonPicture':'Picture','BusinessProcess':'Flowchart'}


def data_path(path):
    directory,_,_=path.rpartition('/')
    folder=directory.rpartition('/')[2]
    return path.endswith('.xml') and any(
        folder==configuration_export.folder(kind) for kind in DECLARATION_OWNERS)


def input_path(path):
    for kind,codec in RESOURCE_OWNERS.items():
        if path.startswith(configuration_export.folder(kind)+'/'):
            prefix='/Ext/'+codec
            if path.endswith(prefix+'.xml') or prefix+'/' in path:
                return True
    return data_path(path) or (path.startswith(('StyleItems/','Subsystems/'))
                               and path.count('/')==1 and path.endswith('.xml'))


def replacement_edits(source,target,old,new,root,platform):
    """Select verified standalone records whose owners keep their identities."""
    for oid in sorted(old.keys()&new.keys()):
        left,right=old[oid],new[oid]
        path,kind=right['path'],right['kind']
        if kind not in {'StyleItem','Subsystem'}|RESOURCE_OWNERS.keys()|DECLARATION_OWNERS or any(
                left[key]!=right[key] for key in ('kind','name','path','parent_id')):
            continue
        if kind=='Subsystem':
            if (right['parent_id']!=root or any(extension_lifecycle.is_own(row) for row in (left,right))
                    or configuration_export.file_equal(path,source,target)
                    or extension_lifecycle.collection_order(old,oid,kind)!=extension_lifecycle.collection_order(new,oid,kind)):
                continue
            declarations=(extension_properties.declaration(files[path],oid,kind,right['name'])[:2]
                          for files in (source,target))
            before,after=([name for _,_,name in partial_subsystem_content.items(tree,scopes)]
                          for tree,scopes in declarations)
            if before!=after:
                yield oid,{path},{path}
            continue
        if kind in RESOURCE_OWNERS:
            (key,route),=object_resources.routes({oid:right},codecs={RESOURCE_OWNERS[kind]}).items()
            primary=route['path']
            if primary in target and (primary in source or route['codec']=='Flowchart'):
                before,after=({file for file in files if object_resources.matches(route,file)} for files in (source,target))
                if any(not configuration_export.file_equal(file,source,target) for file in before|after):
                    yield key,before,after
        if kind in DECLARATION_OWNERS:
            if configuration_export.file_equal(path,source,target):
                continue
            (_,old_scopes,old_node),(_,new_scopes,new_node)=(extension_properties.declaration(files[path],oid,kind,right['name'])
                                                          for files in (source,target))
            parent=right['parent_id']
            if not all(extension_lifecycle.is_own(row) for row in (left,right)):
                groups=extension_properties.editable_inline_data(kind,old_node,new_node)
                if parent==root and (extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes,
                                                                       groups=groups)
                        or kind in extension_adopted_type.TYPE_OWNERS
                        and extension_adopted_type.changed(old_node,new_node,old_scopes,new_scopes)):
                    yield oid,{path},{path}
                continue
            if parent!=root and not all(extension_lifecycle.is_own_child_owner(records,parent,root,kind)
                                        for records in (old,new)):
                continue
            data_edit=extension_properties.changed_data(kind,old_node,new_node,old_scopes,new_scopes)
            default_edit=(kind in extension_lifecycle.FORM_OWNERS
                    and extension_lifecycle.collection_order(old,oid,'Form')==extension_lifecycle.collection_order(new,oid,'Form')
                    and extension_lifecycle.owner_form_roles(left,old)!=extension_lifecycle.owner_form_roles(right,new))
            q=configuration_export.Q
            standalone_enum=(kind=='Enum' and all(row['files']==[path]
                and all(node.tag==q+'EnumValue' for node in row['node'].findall(q+'ChildObjects/*')) for row in (left,right)))
            reference_edit=extension_properties.changed_reference_fields(kind,old_node,new_node,old_scopes,new_scopes)
            string_slots=(extension_properties.data_layout(kind,platform).get('string_slots',{})
                          if kind in extension_properties.STRING_PROPERTY_OWNERS else {})
            string_edit=any(old_node.findtext(field)!=new_node.findtext(field)
                            for field in (q+'Properties/'+q+name for name in string_slots))
            if data_edit or default_edit or standalone_enum or reference_edit or string_edit:
                yield oid,{path},{path}
            continue
        if kind=='StyleItem':
            if configuration_export.file_equal(path,source,target):
                continue
            colors=[]
            for files in (source,target):
                _,scopes,node=extension_properties.declaration(files[path],oid,kind,right['name'])
                colors.append(extension_properties.literal_style_color(node,scopes))
            if all(colors) and colors[0]!=colors[1]:
                yield oid,{path},{path}
            continue


def write_files(directory,files,names):
    for name in sorted(names):
        destination=directory/name
        destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(files[name])


def stage_whole_export(directory,source,target):
    unchanged={name for name in target if configuration_export.file_equal(name,source,target)}
    write_files(directory,source,unchanged)
    write_files(directory,target,target.keys()-unchanged)


@contextmanager
def open_bootstrapped_records(compiler,source,target,platform,prefix):
    """Compile the complete target with ibcmd and open its native records."""
    scope=compiler.work/(prefix+'-sources')
    stage_whole_export(scope,source,target)
    rebuilt=compiler.work/(prefix+'-rebuild.cfe')
    compiler.bootstrap_extension(scope,rebuilt,platform)
    with extension_image.open_records(rebuilt,extension_image.read(rebuilt)) as records:
        yield records


def compile_reordered_children(compiler, source, before, previous, target, working, candidate, platform, *, compile_target):
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2] for files in (previous,target))
    root=before.manifest.root_id
    changed={oid for oid,record in old.items() if record['parent_id']==root and oid in new
             and record['path']==new[oid]['path'] and not configuration_export.file_equal(record['path'],previous,target)}
    edits=extension_lifecycle.child_permutations(old,new,changed,root)
    if not edits:
        return False
    updates={}
    order=extension_lifecycle.collection_order
    with extension_image.open_records(source,before) as original:
        for oid,classes in edits.items():
            kind=old[oid]['kind']
            body=original[oid]
            _,stored,_=native_collections.groups(body,oid,kind,platform,classes.values())
            if any(stored.get(cls)!=order(old,oid,child) for child,cls in classes.items()):
                raise ValueError('Native extension child order differs from the verified source: '+oid)
            members={child:cls for cls,ids in stored.items() for child in ids}
            target_order={cls:order(new,oid,child) for child,cls in classes.items()}
            updates[oid]=native_collections.replace_members(body,oid,kind,platform,members,target_order,{})
    base=compiler.work/'reordered-children.cfe'
    staged=extension_image.install_records(source,before,base,updates)
    options=dict(backend='ibcmd',executable=str(compiler.executable),base_cf=str(base))
    request=dict(compiler=options,compiler_timeout_seconds=compiler.timeout_seconds)
    with ibcmd_backend.Compiler(request) as overlay:
        try:
            compile_target(overlay,working,candidate,platform,source_image=staged)
        except ibcmd_backend.CompilationRejected as error:
            if error.codes!={'no_changes'}:
                raise
            shutil.copyfile(base,candidate)
    return True


def compile_stored_children(compiler, source, before, previous, target, working, candidate, platform, *, compile_target):
    """Rebuild a verified child collection and retain all other packed entries."""
    _, _, old, _ = configuration_export.inventory(previous.base, file_backed=True, files=previous)
    _, _, new, root = configuration_export.inventory(target.base, file_backed=True, files=target)
    owners = set()
    files = set()
    branches = {'added': set(), 'removed': set()}
    for direction, selected, inventory in (('added', new.keys()-old.keys(), new),
                                           ('removed', old.keys()-new.keys(), old)):
        for oid in selected:
            row = inventory[oid]
            parent, kind = row['parent_id'], row['kind']
            if (parent == root['id'] or not extension_lifecycle.is_own(row)
                    or not all(extension_lifecycle.is_own_child_owner(records, parent, root['id'], kind)
                               for records in (old, new))):
                continue
            if any(old[parent][field] != new[parent][field] for field in ('kind', 'name', 'path', 'parent_id')):
                continue
            branches[direction].add(oid)
            owners.add(parent)
            files.update(row['files'])
    if not owners:
        return False
    files.update(old[oid]['path'] for oid in owners)
    changed = {path for path in previous.keys() | target.keys()
               if not configuration_export.file_equal(path, previous, target)}
    edits = changed & files
    mixed = bool(changed - edits)

    scope = compiler.work/'stored-children-sources'
    write_files(scope, previous, previous.keys() - edits)
    write_files(scope, target, target.keys() & edits)
    rebuilt = compiler.work/'stored-children.cfe'
    compiler.bootstrap_extension(scope, rebuilt, platform)
    image = extension_image.read(rebuilt)
    delta = extension_image.delta(before, image)
    for direction, ids in branches.items():
        records = set(delta[direction])
        if {key for key in records if '.' not in key} != ids or any(
                key.partition('.')[0] not in ids for key in records):
            raise ValueError('Compiled extension branch changed native records outside its child set')
    if not owners <= set(delta['changed']):
        raise ValueError('Compiled extension child collection did not update its owner')
    with extension_image.open_records(source, before) as original:
        root_body = original[root['id']]
    retained = set(delta['changed']) - owners - {root['id']}
    branch = compiler.work/'compiled-children.cfe' if mixed else candidate
    staged = extension_image.restore_packed(source, before, rebuilt, image, retained, branch, root_body=root_body)
    if mixed:
        options = dict(backend='ibcmd', executable=str(compiler.executable), base_cf=str(branch))
        request = dict(compiler=options, compiler_timeout_seconds=compiler.timeout_seconds)
        with ibcmd_backend.Compiler(request) as overlay:
            compile_target(overlay,working,candidate,platform,source_image=staged)
        actual = extension_image.read(candidate).records
        protected = owners | set(delta['added'])
        if any(actual.get(key) != staged.records[key] for key in protected) or set(delta['removed']) & actual.keys():
            raise ValueError('Extension edits overlap a compiled child collection')
    return True


def scoped_configuration(raw,root,owners):
    q=configuration_export.Q
    expected={(q+row['kind'],row['name']) for row in owners}
    _,_,definition=extension_properties.declaration(raw,root['id'],'Configuration',root['name'])
    children=definition.find(q+'ChildObjects')
    if children is None:
        raise ValueError('Scoped records require CFE root registrations')
    ordered=[(child.tag,child.text) for child in children if (child.tag,child.text) in expected]
    if len(ordered)!=len(expected) or set(ordered)!=expected:
        raise ValueError('Scoped record has no unique CFE root registration')
    return configuration_export.replace_root_registrations(raw,ordered)


def recover_chart_tables(compiler,source,target,owners,inventory,platform):
    charts=[row for row in owners if row['kind']==chart_tabular_compile.CHART]
    if not charts or not platform_profiles.legacy(platform):
        return {}
    image=extension_image.read(compiler.base)
    candidates={}
    with extension_image.open_records(compiler.base,image) as records:
        for row in charts:
            oid,name,path=(row[key] for key in ('id','name','path'))
            tree,scopes,node=extension_properties.declaration(target[path],oid,row['kind'],name)
            _,old_scopes,old_node=extension_properties.declaration(source[path],oid,row['kind'],name)
            if 'TabularSection' not in extension_properties.changed_data(row['kind'],old_node,node,old_scopes,scopes):
                continue
            candidates[oid]=tree,scopes,node.findall(chart_tabular_compile.SECTIONS),records[oid]
    if not candidates:
        return {}
    context=compiler_type_context.extension_context(source['Configuration.xml'],platform,'chart-table-context')
    return chart_tabular_compile.compile_collections(compiler,candidates,context,lambda: inventory,platform,replace_existing=True)


def recover_adopted_exchange_data(compiler,source,target,owners,inventory,platform):
    """Compile the plan's own rows in a regular CF and preserve its adopted body."""
    kind='ExchangePlan'
    candidates,names={},{}
    for row in owners:
        if row['kind']!=kind or extension_lifecycle.is_own(row):
            continue
        oid,name,path=(row[key] for key in ('id','name','path'))
        tree,scopes,node=extension_properties.declaration(target[path],oid,kind,name)
        _,old_scopes,old_node=extension_properties.declaration(source[path],oid,kind,name)
        groups=extension_properties.editable_inline_data(kind,old_node,node)
        if not extension_properties.changed_data(kind,old_node,node,old_scopes,scopes,groups=groups):
            continue
        retained=extension_properties.retained_adopted_rows(old_node,node,old_scopes,scopes,groups)
        entries=extension_properties.project_own_inline_rows(node,groups,retained)
        candidates[oid]=tree,scopes,entries
        names[oid]=name
    if not candidates:
        return {}
    context=compiler_type_context.extension_context(source['Configuration.xml'],platform,'exchange-inline-context')
    donor=chart_tabular_compile.compile_exchange_records(compiler,candidates,context,lambda:inventory,platform,names)
    baseline=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,baseline) as records:
        replacements={}
        for oid,(tree,scopes,_) in candidates.items():
            path=inventory[oid]['path']
            compiled_xml=xml_namespaces.render(tree,'',scopes).encode('utf-8')
            replacements[oid]=extension_properties.install_adopted_inline_data(
                records[oid],donor[oid],source[path],target[path],oid,kind,names[oid],platform,
                compiled_xml=compiled_xml,compiled_own=True)
    return replacements


def stage_replacements(work,source,target,edits,replacements,*,directory='without-scoped-record-edits'):
    old_files={path for key,paths,_ in edits if key in replacements for path in paths}
    new_files={path for key,_,paths in edits if key in replacements for path in paths}
    staged=work/directory
    write_files(staged,target,target.keys()-new_files)
    write_files(staged,source,old_files)
    return staged,configuration_export.index_files(staged),replacements


def compile_adopted_types(compiler,target,inventory,owners,platform):
    adopted=[row for row in owners if extension_adopted_type.matches(row)]
    if not adopted:
        return {}
    definitions={}
    declarations={}
    for row in adopted:
        oid,name=row['id'],row['name']
        _,scopes,node=extension_properties.declaration(target[row['path']],oid,row['kind'],name)
        definitions[oid]=row,node
        values=extension_adopted_type.declaration(node,scopes)
        for suffix,value in zip(('Check','Extend'),values):
            if value is not None:
                field=ET.Element(configuration_export.Q+'Type')
                field.extend(value)
                declarations[oid+suffix]=field,scopes
    patterns={}
    if declarations:
        context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'adopted-type')
        patterns=compiler_type_context.compile_patterns(compiler,context,lambda:inventory,declarations,platform,
                                                        label='Adopted type')
    image=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,image) as records:
        return {oid:extension_adopted_type.install(records[oid],row,node,patterns.get(oid+'Check'),patterns.get(oid+'Extend'),platform)
                for oid,(row,node) in definitions.items()}


def compile_adopted_member_types(compiler,source,target,owners,inventory,platform):
    projected={}
    declarations={}
    edits={}
    for row in owners:
        oid,kind,name,path=(row[key] for key in ('id','kind','name','path'))
        if kind not in extension_member_types.OWNERS:
            continue
        before,after=(extension_properties.declaration(files[path],oid,kind,name) for files in (source,target))
        changes=extension_member_types.changes(before,after)
        if not changes:
            continue
        edits[oid]=(kind,before[1],changes)
        projected[path]=extension_member_types.compiler_view(source[path],target[path],before,after,changes)
        scopes=after[1]
        for (_,key),(_,node) in changes.items():
            checked,addition=extension_adopted_type.declaration(node,scopes)
            if addition is not None and platform_profiles.version_parts(platform)[:3]<(8,3,20):
                raise ValueError('Expanding an adopted inline Type requires platform 8.3.20 or newer')
            for suffix,value in (('Check',checked),('Extend',addition)):
                if value is not None:
                    field=ET.Element(configuration_export.Q+'Type')
                    field.extend(value)
                    declarations[oid+key+suffix]=(field,scopes)
    if not edits:
        return {}
    directory=compiler.work/'adopted-member-types-xml'
    directory.mkdir()
    write_files(directory,target,target.keys()-projected.keys())
    write_files(directory,projected,projected)
    compiled=compile_replacements(compiler,source,configuration_export.index_files(directory),platform)
    replacements=compiled[2] if compiled is not None else {}
    patterns={}
    if declarations:
        context=compiler_type_context.extension_context(target['Configuration.xml'],platform,'adopted-member-types')
        patterns=compiler_type_context.compile_patterns(compiler,context,lambda:inventory,declarations,platform,
                                                        label='Adopted inline field type')
    image=extension_image.read(compiler.base)
    with extension_image.open_records(compiler.base,image) as records:
        for oid,(kind,scopes,changes) in edits.items():
            before=replacements[oid] if oid in replacements else records[oid]
            replacements[oid]=extension_member_types.install(before,kind,platform,scopes,changes,patterns,oid)
    return replacements


def compile_replacements(compiler,source,target,platform):
    if not any(input_path(path) and not configuration_export.file_equal(path,source,target) for path in source.keys()|target.keys()):
        return None
    _,_,old,_=configuration_export.inventory(source.base,file_backed=True,files=source)
    _,_,new,root=configuration_export.inventory(target.base,file_backed=True,files=target)
    edits=list(replacement_edits(source,target,old,new,root['id'],platform))
    if not edits:
        return None
    keys={key for key,_,_ in edits}
    new_files={path for _,_,paths in edits for path in paths}
    owners=[new[oid] for oid in sorted({key.partition('.')[0] for key in keys})]
    replacements=compile_adopted_member_types(compiler,source,target,owners,new,platform)
    if replacements:
        return stage_replacements(compiler.work,source,target,edits,replacements,
                                  directory='without-adopted-member-type-edits')
    replacements=compile_adopted_types(compiler,target,new,owners,platform)
    if replacements:
        return stage_replacements(compiler.work,source,target,edits,replacements)
    languages=[row for row in new.values() if row['kind']=='Language' and row['parent_id']==root['id']]
    scope=compiler.work/'scoped-record-sources'
    scope.mkdir()
    if any(row['kind'] in (DECLARATION_OWNERS-{'Enum'})|{'Subsystem'} or row['kind']=='Enum'
           and extension_lifecycle.collection_order(new,row['id'],'Form') for row in owners):
        scoped_files=set(target)-{'Configuration.xml'}
        stage_whole_export(scope,source,target)
    else:
        config=scoped_configuration(target['Configuration.xml'],root,owners+languages)
        (scope/'Configuration.xml').write_bytes(config)
        scoped_files=new_files|{row['path'] for row in owners+languages}
        write_files(scope,target,scoped_files)
    isolated=compiler.work/'scoped-records.cfe'
    expected=target
    adopted={row['id']:row for row in owners if row['kind'] in extension_properties.ADOPTED_INLINE_DATA_COLLECTIONS
             and not extension_lifecycle.is_own(row)}
    subsystems={row['id']:row for row in owners if row['kind']=='Subsystem'}
    projected_files={}
    for oid,row in adopted.items():
        path=row['path']
        projected=extension_properties.project_adopted_inline_data(
            source[path],target[path],oid,row['kind'],row['name'],platform)
        if projected!=target[path]:
            projected_files[path]=projected
    if projected_files:
        write_files(scope,projected_files,projected_files)
        expected=configuration_export.index_files(scope)
    replacements={}
    try:
        compiler.bootstrap_extension(scope,isolated,platform)
    except ibcmd_backend.CompilationRejected:
        replacements=recover_chart_tables(compiler,source,target,owners,new,platform)
        replacements.update(recover_adopted_exchange_data(compiler,source,target,owners,new,platform))
        if not replacements:
            raise
        if keys-replacements.keys():
            write_files(scope,source,{new[oid]['path'] for oid in replacements})
            expected=configuration_export.index_files(scope)
            try:
                compiler.bootstrap_extension(scope,isolated,platform)
            except ibcmd_backend.CompilationRejected:
                # The preserved account chart can still require the native CFE base.
                return stage_replacements(compiler.work,source,target,edits,replacements)
    remaining=keys-replacements.keys()
    if remaining:
        exported=compiler.work/'scoped-record-export'
        compiler.export_extension(isolated,exported,platform)
        actual=configuration_export.index_files(exported,exclude={'Configuration.xml','ConfigDumpInfo.xml'})
        if actual.keys()!=scoped_files or any(not configuration_export.file_equal(name,expected,actual) for name in actual):
            raise ValueError('Isolated CFE records differ from their whole target files')
        image=extension_image.read(isolated)
        with extension_image.open_records(isolated,image) as records:
            replacements.update((key,records[key]) for key in remaining)
        if remaining & (adopted.keys()|subsystems.keys()):
            baseline=extension_image.read(compiler.base)
            with extension_image.open_records(compiler.base,baseline) as records:
                for key in remaining & adopted.keys():
                    row=adopted[key]
                    path=row['path']
                    replacements[key]=extension_properties.install_adopted_inline_data(
                        records[key],replacements[key],source[path],target[path],key,row['kind'],row['name'],platform,
                        compiled_xml=expected[path])
                for key in remaining & subsystems.keys():
                    row=subsystems[key]
                    path=row['path']
                    body=extension_property_states.transfer_subsystem_content(records[key],replacements[key],key)
                    replacements[key]=extension_properties.transfer_common_properties(
                        body,replacements[key],source[path],target[path],key,row['kind'],row['name'])
    return stage_replacements(compiler.work,source,target,edits,replacements)
