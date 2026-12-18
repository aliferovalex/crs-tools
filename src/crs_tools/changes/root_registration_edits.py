"""Verify native root collections and the registrations of renamed objects."""
import json
from dataclasses import dataclass
from typing import Optional
from xml.etree import ElementTree as E

from crs_tools.changes import bootstrap_context
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.exports import configuration_export as export
from crs_tools.exports import export_coverage
from crs_tools.formats import cf_records
from crs_tools.repository.cf_versions import updated_record_versions
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_collections
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_object_reader
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


PLAN_FILE='Configuration.Children.json'


@dataclass(frozen=True)
class RootEdit:
    raw: bytes
    collections: dict
    default_roles: Optional[dict]
    default_language: Optional[dict]
    properties: dict


def has_edits(review):
    return any(review.get(field) for field in ('root_registrations','root_default_roles','root_default_language','root_properties'))


def classes():
    return {row['xml_name']:row['item_class_id'] for row in metadata_structure.profile('Configuration')['collections']
            if row['storage']=='stored_name' and row.get('item_class_id')}


def children(data):
    root=data['root_id']
    return {oid:row['class_id'] for oid,row in data['objects'].items() if row['parent_id']==root}


def source_body_groups(data,original,platform):
    root=data['root_id'];ownership=children(data)
    _,groups,_=native_collections.groups(original,root,'Configuration',platform,ownership.values())
    if {oid:cls for cls,members in groups.items() for oid in members}!=ownership:
        raise ValueError('Source native collections differ from coherent child ownership')
    return groups


def xml_renames_only(data, before, after, relocated):
    """Prove that the whole root XML differs only in verified registration names."""
    root = data['root_id']
    if root in relocated:
        return False
    classes_by_name = classes()
    renames = {}
    for oid, move in relocated.items():
        obj = data['objects'][oid]
        if obj['parent_id'] != root:
            continue
        old, new = move['before'], move['after']
        key = (old['kind'], old['name'])
        if (old['kind'] != new['kind'] or old['name'] == new['name']
                or classes_by_name.get(old['kind']) != obj['class_id'] or key in renames):
            return False
        renames[key] = new['name']
    if not renames:
        return False

    return registration_names_equal(before,after,'Configuration.xml',root,'Configuration',renames)


def registration_names_equal(before, after, path, oid, kind, renames):
    """Compare whole XML after applying only known stored registration names."""
    text = before.decode('utf-8-sig')
    tree, scopes = xml_namespaces.parse(text)
    declaration = export_coverage.declaration_node(tree, oid, kind)
    q = export_coverage.Q
    containers = declaration.findall(q+'ChildObjects')
    if len(containers) != 1:
        return False
    matched = set()
    for node in containers[0]:
        key = (node.tag.removeprefix(q), node.text)
        if node.tag.startswith(q) and key in renames:
            if node.attrib or len(node) or key in matched:
                return False
            matched.add(key)
            node.text = renames[key]
    return matched == renames.keys() and xml_compare.file_equal(path,
        xml_namespaces.render(tree, text, scopes).encode('utf-8'), after)


def complete_rename_context(root, source, target, descriptors, baseline_files, target_files):
    """Use the partial route's registration proof for a whole XML tree."""
    path = 'Configuration.xml'
    files = set(source[root]['files'])
    if files != set(target[root]['files']) or baseline_files[path] == target_files[path]:
        return None
    relocated = {oid: {'before': source[oid], 'after': target[oid]}
                 for oid in source.keys() & target.keys()
                 if source[oid]['parent_id'] == target[oid]['parent_id'] == root
                 and source[oid]['name'] != target[oid]['name'] and oid in descriptors}
    if not relocated or any(not export.file_equal(name, baseline_files, target_files)
                            for name in files-{path}):
        return None
    objects = {oid: {'parent_id': native_metadata.val(rows[0][3]), 'class_id': native_metadata.val(rows[0][2])}
               for oid, rows in descriptors.items()}
    data = {'root_id': root, 'objects': objects}
    return data if xml_renames_only(data, baseline_files[path], target_files[path], relocated) else None


def same_native_collections(data, original, candidate, platform):
    try:
        before = source_body_groups(data, original, platform)
        extra = children(data).values()
        _, after, _ = native_collections.groups(candidate, data['root_id'], 'Configuration', platform, extra)
    except ValueError:
        return False
    return before == after


def template(data,source,platform):
    root=data['root_id']
    return template_from_body(data,cf_records.read_records(source,{root})[root],platform)


def template_from_body(data,body,platform):
    groups=source_body_groups(data,body,platform)
    plan=template_from_groups(groups)
    documents=native_metadata.Parser(body.decode('utf-8-sig')).documents()
    # Stored collections can still be edited on roots with an unknown property layout.
    try:
        roles=native_configuration_reader.default_roles(documents,data['root_id'],platform)
    except ValueError:
        pass
    else:
        if not set(roles)<=set(groups.get(classes()['Role'],())):
            raise ValueError('Source Configuration DefaultRoles includes an unregistered role')
        plan['default_roles']=dict(before=list(roles),after=list(roles))
    try:
        language,_=native_configuration_reader.default_language_field(documents,data['root_id'],platform)
    except ValueError:
        pass
    else:
        if language is not None and language not in groups.get(classes()['Language'],()):
            raise ValueError('Source Configuration DefaultLanguage is not a registered language')
        plan['default_language']=dict(before=language,after=language)
    try:
        fields=native_configuration_reader.text_property_fields(documents,data['root_id'],platform)
    except ValueError:
        fields={}
    if fields:
        values={name:native_configuration_reader.normalize_text_property(native_metadata.val(node))
                for name,node in fields.items()}
        plan['properties']={name:dict(before=value,after=value) for name,value in values.items()}
    return plan


def template_from_groups(groups):
    return dict(schema=1,collections={kind:dict(before=groups[cls],after=list(groups[cls]))
        for kind,cls in classes().items() if cls in groups})


def read(data,source,platform,raw):
    root=data['root_id']
    return read_body(data,cf_records.read_records(source,{root})[root],platform,raw)


def decode_plan(raw):
    from crs_tools.changes import commit_artifacts
    value=commit_artifacts.decode(raw)
    if (not isinstance(value,dict) or not {'schema','collections'}<=value.keys()
            or value.keys()-{'schema','collections','default_roles','default_language','properties'} or type(value['schema']) is not int
            or value['schema']!=1 or not isinstance(value['collections'],dict) or value['collections'].keys()-classes().keys()):
        raise ValueError('Invalid root collection plan')
    for kind,entry in value['collections'].items():
        verify_uuid_lists(entry,kind)
    return value


def read_body(data,body,platform,raw):
    root=data['root_id']
    if data['objects'][root]['definition'] is not None:
        raise ValueError('Use Configuration.xml when its source declaration is available')
    value=decode_plan(raw)
    supported=classes()
    groups=source_body_groups(data,body,platform)
    changes={}
    for kind,entry in value['collections'].items():
        cls=supported[kind]
        if cls not in groups:raise ValueError('Source root lacks a requested stored collection slot: '+kind)
        if groups[cls]==entry['after']:continue
        if groups[cls]!=entry['before']:raise ValueError('Root collection changed since the plan was written: '+kind)
        changes[kind]=entry
    assignment=None
    documents=None
    entry=value.get('default_roles')
    if 'default_roles' in value:
        verify_uuid_lists(entry,'DefaultRoles')
    if entry and entry['before']!=entry['after']:
        documents=native_metadata.Parser(body.decode('utf-8-sig')).documents()
        current=list(native_configuration_reader.default_roles(documents,root,platform))
        registered=groups.get(supported['Role'],[])
        if not set(current)<=set(registered):
            raise ValueError('Source Configuration DefaultRoles includes an unregistered role')
        final=changes.get('Role',{}).get('after',registered)
        if not set(entry['after'])<=set(final):
            raise ValueError('Planned Configuration DefaultRoles includes an unregistered role')
        if current!=entry['after']:
            if current!=entry['before']:
                raise ValueError('Configuration DefaultRoles changed since the plan was written')
            assignment=entry
    language=None
    if 'default_language' in value:
        entry=value['default_language']
        if (not isinstance(entry,dict) or entry.keys()!={'before','after'}
                or any(oid is not None and (not isinstance(oid,str)
                    or oid==native_metadata.ZERO or native_identity.identifier(oid)!=oid) for oid in entry.values())):
            raise ValueError('DefaultLanguage requires before and after language UUIDs or null')
        if entry['before']!=entry['after']:
            if documents is None:
                documents=native_metadata.Parser(body.decode('utf-8-sig')).documents()
            current,_=native_configuration_reader.default_language_field(documents,root,platform)
            registered=groups.get(supported['Language'],[])
            if current is not None and current not in registered:
                raise ValueError('Source Configuration DefaultLanguage is not a registered language')
            final=changes.get('Language',{}).get('after',registered)
            if entry['after'] is not None and entry['after'] not in final:
                raise ValueError('Planned Configuration DefaultLanguage is not a registered language')
            if current!=entry['after']:
                if current!=entry['before']:
                    raise ValueError('Configuration DefaultLanguage changed since the plan was written')
                language=entry
    properties=read_text_edits(value.get('properties',{}),body,documents,root,platform)
    if changes or assignment or language or properties:
        return RootEdit(raw,changes,assignment,language,properties)
    return None


def text_edits(requested):
    """Validate and normalize the requested scalar delta before reading a snapshot."""
    if not isinstance(requested,dict) or requested.keys()-native_configuration_reader.TEXT_PROPERTY_NAMES:
        raise ValueError('Unknown Configuration text property')
    normalize=native_configuration_reader.normalize_text_property
    edits={}
    for name,entry in requested.items():
        if (not isinstance(entry,dict) or entry.keys()!={'before','after'}
                or not all(isinstance(value,str) for value in entry.values())):
            raise ValueError('Configuration text property requires before and after strings: '+name)
        before=normalize(entry['before'])
        after=normalize(entry['after'])
        if before!=after:
            edits[name]=dict(before=before,after=after)
    return edits


def read_text_edits(requested,body,documents,root,platform):
    edits=text_edits(requested)
    if not edits:
        return {}
    if documents is None:
        documents=native_metadata.Parser(body.decode('utf-8-sig')).documents()
    fields=native_configuration_reader.text_property_fields(documents,root,platform)
    changes={}
    for name,entry in edits.items():
        if name not in fields:
            raise ValueError('Unsupported native Configuration text property: '+name)
        current=native_configuration_reader.normalize_text_property(native_metadata.val(fields[name]))
        if current==entry['after']:continue
        if current!=entry['before']:
            raise ValueError('Configuration text property changed since the plan was written: '+name)
        changes[name]=entry
    return changes


def verify_uuid_lists(entry,kind):
    if not isinstance(entry,dict) or entry.keys()!={'before','after'}:
        raise ValueError('Root collection plan requires before and after UUID lists: '+kind)
    for members in entry.values():
        if (not isinstance(members,list) or any(not isinstance(oid,str) or native_identity.identifier(oid)!=oid for oid in members)
                or len(set(members))!=len(members)):
            raise ValueError('Invalid or duplicate root child UUID: '+kind)


def replacements(changes):
    identifiers=classes()
    return {identifiers[kind]:entry['after'] for kind,entry in changes.items()}


def compiler_registrations(changes, supplied_external_sources):
    """Keep registrations compiled separately from the native CF out of bootstrap."""
    if not supplied_external_sources:
        return changes
    kind='ExternalDataSource'
    entry=changes[kind]
    after=[oid for oid in entry['after'] if oid not in supplied_external_sources]
    projected=dict(changes)
    if after==entry['before']:
        projected.pop(kind)
    else:
        projected[kind]=dict(entry,after=after)
    return projected


def install_supplied_registrations(body, root, platform, changes, projected, carried, supplied_external_sources):
    """Bind the donor registrations before applying the complete root plan."""
    kind='ExternalDataSource'
    cls=classes()[kind]
    desired=[oid for oid in changes[kind]['after'] if oid not in carried.get(cls,())]
    if not supplied_external_sources<=set(desired):
        raise ValueError('Supplied external branches do not match the root plan')
    ordinary=[oid for oid in desired if oid not in supplied_external_sources]
    _, groups, _=native_collections.groups(body,root,'Configuration',platform,{cls})
    compiled=groups.get(cls,[])
    expected=ordinary if kind in projected else [oid for oid in ordinary if oid in compiled]
    if compiled!=expected:
        raise ValueError('Compiled external source registrations differ from the ordinary root plan')
    children={oid:group for group,members in groups.items() for oid in members}
    additions=dict.fromkeys(set(desired)-set(compiled),cls)
    return native_collections.replace_members(
        body,root,'Configuration',platform,children,{cls:desired},additions)


def reconcile_relations(relation,registrations):
    """Apply proven collection membership changes to the root's ownership links."""
    pairs = native_metadata.metadata_relations(relation)
    for row in registrations.values():
        before,after = set(row['before']),set(row['after'])
        for oid in before-after:
            if pairs.get(oid) == 1:
                pairs.pop(oid)
        for oid in row['after']:
            if oid not in before:
                pairs[oid] = 1
    atom = native_metadata.atom
    return [atom(len(pairs)),*[atom(oid) for oid in pairs],*[atom(flag) for flag in pairs.values()]]


def carried_members(data,changes):
    identifiers=classes();result={}
    for kind,entry in changes.items():
        kept=[oid for oid in entry['after'] if oid in data['objects'] and data['objects'][oid]['definition'] is None]
        if kept:result[identifiers[kind]]=kept
    return result


def carried_positions(changes,carried):
    identifiers=classes();result={}
    for kind,entry in changes.items():
        positions={oid:position for position,oid in enumerate(entry['before'])}
        kept=set(carried.get(identifiers[kind],()))
        for position,oid in enumerate(entry['after']):
            if oid in kept:result[oid]=(positions[oid],position)
    return result


def unique_names(names):
    seen=set()
    for cls,name in names:
        key=(cls,name.casefold())
        if key in seen:raise ValueError('Root member name collides in its class: '+name)
        seen.add(key)


def prove_renames(data,source,platform,renamed,changes,new,*,read_source=None):
    """Bind renamed top-level UUIDs and check final names by native class."""
    from crs_tools.formats import native_metadata as native

    if read_source is None:
        def read_source(ids):
            return cf_records.read_records(source,ids)
    root=data['root_id']
    groups=source_body_groups(data,read_source({root})[root],platform)
    slots=replacements(changes)
    affected={data['objects'][oid]['class_id'] for oid in renamed}
    positions={oid:position for cls in affected for position,oid in enumerate(groups.get(cls,()))}
    if set(renamed)-positions.keys():raise ValueError('Renamed member is absent from its native root collection')
    final={cls:slots.get(cls,groups[cls]) for cls in affected}
    hidden={oid for members in final.values() for oid in members
            if oid in data['objects'] and data['objects'][oid]['definition'] is None}
    raws=read_source(set(renamed)|hidden)
    names={}
    for oid,raw in raws.items():
        docs=native.Parser(raw.decode('utf-8-sig')).documents()
        node=native_identity.common_identity(docs,oid,renamed[oid]['before']['name'] if oid in renamed else None)
        names[oid]=native.val(node[2])
    def final_name(oid):
        if oid in renamed:return renamed[oid]['after']['name']
        if oid in names:return names[oid]
        return (new[oid] if oid in new else data['objects'][oid])['definition']['name']
    unique_names((cls,final_name(oid)) for cls,members in final.items() for oid in members)
    return {oid:dict(class_id=data['objects'][oid]['class_id'],position=positions[oid],
                    before=names[oid],after=row['after']['name']) for oid,row in renamed.items()}


def verify_renames(data,proof,objects,changes,new):
    """Check current names and applicable header positions against the native proof."""
    from crs_tools.formats import native_metadata as native

    root=data['root_id'];slots=replacements(changes);affected={row['class_id'] for row in proof.values()}
    current={}
    for oid,docs in objects.items():
        row=docs[0];cls=native.val(row[2])
        if native.val(row[3])==root and cls in affected:
            current.setdefault(cls,{})[oid]=native.val(row[9])
    expected={cls:set() for cls in affected}
    for oid,row in data['objects'].items():
        if row['parent_id']==root and row['class_id'] in affected:expected[row['class_id']].add(oid)
    if {cls:set(members) for cls,members in current.items()}!=expected:
        raise ValueError('Renamed root collections differ from the current source context')
    for oid,row in proof.items():
        meta=objects[oid][0]
        if (current.get(row['class_id'],{}).get(oid)!=row['before']
                or native.val(meta[4])!=root and native.val(meta[10])!=str(row['position'])):
            raise ValueError('Renamed root member differs from the current source context: '+oid)
    unique_names((cls,proof[oid]['after'] if oid in proof else
                  new[oid]['definition']['name'] if oid in new else members[oid])
                 for cls,members in current.items() for oid in slots.get(cls,members))


def default_role_replacements(data, changes, new, platform, read_source):
    """Derive a replacement for every assigned role removed from the root."""
    roles = changes.get('Role')
    if not roles:
        return None
    removed = set(roles['before']) - set(roles['after'])
    if not removed:
        return None
    root = data['root_id']
    body = native_metadata.Parser(read_source({root})[root].decode('utf-8-sig')).documents()
    before = native_configuration_reader.default_roles(body, root, platform)
    selected = removed.intersection(before)
    if not selected:
        return None
    if not set(before) <= set(roles['before']):
        raise ValueError('Source Configuration DefaultRoles includes an unregistered role')
    role_class = classes()['Role']
    names = {oid: new[oid]['definition']['name'] for oid in roles['after'] if oid in new
             and new[oid]['class_id'] == role_class and new[oid]['parent_id'] == root}
    unique_names((role_class, name) for name in names.values())
    by_name = {name.casefold(): oid for oid, name in names.items()}
    mapping = {}
    for oid, source in read_source(selected).items():
        declaration = data['objects'][oid]['definition']
        docs = native_metadata.Parser(source.decode('utf-8-sig')).documents()
        identity = native_identity.common_identity(docs, oid, declaration['name'] if declaration else None)
        name = native_metadata.val(identity[2])
        replacement = by_name.get(name.casefold())
        if replacement is None:
            raise ValueError('Removing an assigned default role requires a same-name replacement: ' + name)
        mapping[oid] = replacement
    if mapping.keys() != selected or len(set(mapping.values())) != len(mapping):
        raise ValueError('Ambiguous native Configuration default role replacement')
    return dict(before=list(before), after=[mapping.get(oid, oid) for oid in before],
                names={oid: names[oid] for oid in mapping.values()})


def default_reference_plans(data, edit, new, target, platform, read_source):
    roles=edit.default_roles
    language=edit.default_language
    wanted=set(roles['after']) if roles else set()
    if language and language['after'] is not None:wanted.add(language['after'])
    retained=wanted-new.keys()
    bodies=read_source(retained) if retained else {}
    names={};identities={};documents={}
    for oid in wanted:
        if oid in new:
            names[oid]=new[oid]['definition']['name']
        else:
            definition=data['objects'][oid]['definition']
            body=documents[oid]=native_metadata.Parser(bodies[oid].decode('utf-8-sig')).documents()
            identity=identities[oid]=native_identity.common_identity(body,oid,definition['name'] if definition else None)
            names[oid]=target.get(oid,{}).get('name',native_metadata.val(identity[2]))
    if roles:
        role_names={oid:names[oid] for oid in roles['after']}
        unique_names((classes()['Role'],name) for name in role_names.values())
        roles=dict(roles,explicit=True,names=role_names)
    else:
        roles=default_role_replacements(data,edit.collections,new,platform,read_source)
    if language and (oid:=language['after']) is not None:
        if oid in target:
            code=target[oid]['node'].findtext(export.Q+'Properties/'+export.Q+'LanguageCode')
            if not code:raise ValueError('Submitted language has no LanguageCode')
        else:
            code=native_object_reader.language_code(documents[oid],identities[oid])
        language=dict(language,name=names[oid],code=code)
    return roles,language


def diff(changes, default_roles=None, default_language=None, text_properties=None):
    from crs_tools.changes.object_changes import file_diff

    def representation(version):
        value={kind:entry[version] for kind,entry in sorted(changes.items())}
        if default_roles:
            value['DefaultRoles'] = default_roles[version]
        if default_language:
            value['DefaultLanguage'] = default_language[version]
        if text_properties:
            value['properties']={name:entry[version] for name,entry in sorted(text_properties.items())}
        return (json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode('utf-8')

    return file_diff(representation('before'),representation('after'),PLAN_FILE)


def compiler_inputs(data,body,platform,inputs,changes,*,default_roles=None,default_language=None,text_properties=None):
    """Project changed root collections into the temporary declaration."""
    from crs_tools.exports.configuration_inventory import ROOT_RESOURCE_PLAN

    virtual,files=bootstrap_context.root_context_inputs(data,body,platform,
        {name:raw for name,raw in inputs.items() if name not in (PLAN_FILE,ROOT_RESOURCE_PLAN)},with_dependencies=True)
    raw=files['Configuration.xml'].decode('utf-8')
    xml,scopes=xml_namespaces.parse(raw);children_node=xml[0].find(export.Q+'ChildObjects')
    children_node[:]=[node for node in children_node if node.tag.removeprefix(export.Q) not in changes]
    for kind,entry in changes.items():
        for oid in entry['after']:
            definition=data['objects'][oid]['definition']
            if definition is not None:E.SubElement(children_node,export.Q+kind).text=definition['name']
    properties=xml[0].find(export.Q+'Properties')
    for name,entry in (text_properties or {}).items():
        E.SubElement(properties,export.Q+name).text=entry['after']
    if default_language:
        node=E.SubElement(properties,export.Q+'DefaultLanguage')
        if default_language['after'] is not None:
            node.text='Language.'+default_language['name']
    if default_roles:
        from crs_tools.formats import xml_qnames

        roles = E.SubElement(properties, export.Q+'DefaultRoles')
        names = default_roles['names']
        for oid in default_roles['after']:
            if oid not in names:
                continue
            entry = E.SubElement(roles, compiled_graph.XR+'Item', {xml_qnames.XSI+'type': 'xr:MDObjectRef'})
            scopes.declarations[entry] = {'xr': xml_namespaces.READABLE}
            entry.text = 'Role.' + names[oid]
    files['Configuration.xml']=xml_namespaces.render(xml,raw,scopes).encode('utf-8')
    return virtual,files


def compile_root_properties(compiler,data,body,platform,*,roles=None,language=None,text_properties=None):
    """Compile root properties without including temporary objects in the packet."""
    return compile_root_property_records(compiler,data,body,platform,roles=roles,language=language,
                                         text_properties=text_properties)[data['root_id']]


def compile_root_property_records(compiler,data,body,platform,*,roles=None,language=None,text_properties=None):
    from crs_tools.changes import native_owner_paths
    from crs_tools.exports.export_snapshot import write_files
    from crs_tools.changes.native_owner_paths import stored_path

    root=data['root_id']
    scope=dict(root_id=root,files={},objects={root:data['objects'][root]})
    routes={};changes={}
    if language:
        oid=language['after']
        changes['Language']={'after':[] if oid is None else [oid]}
        if oid is not None:
            routes[oid]=dict(kind='Language',owner_name=language['name'])
    if roles:
        changes['Role']={'after':roles['after']}
        routes.update((oid,dict(kind='Role',owner_name=name)) for oid,name in roles['names'].items())
    for oid,row in routes.items():
        kind=row['kind']
        scope['objects'][oid]=dict(parent_id=root,class_id=classes()[kind],definition=None)
        row.update(owner_id=oid,declaration=stored_path('Configuration','Configuration.xml',kind,row['owner_name']))
    scope,files=native_owner_paths.compiler_resource_owners(scope,{},None,platform,routes)
    if language and language['after'] is not None:
        path=routes[language['after']]['declaration']
        declaration=E.fromstring(files[path])
        properties=declaration[0].find(export.Q+'Properties')
        E.SubElement(properties,export.Q+'LanguageCode').text=language['code']
        files[path]=E.tostring(declaration,encoding='utf-8',xml_declaration=True)
    _,files=compiler_inputs(scope,body,platform,files,changes,default_roles=roles,
                            default_language=language,text_properties=text_properties)
    directory=compiler.work/'root-properties'
    output=compiler.work/'root-properties.cf'
    write_files(directory,files,exclusive=True)
    compiler.execute('cf','bootstrap',directory,output,'--platform',platform,'--base-free')
    return cf_records.read_records(output,{root,'versions'})


def complete_text_properties(source,target):
    """Select scalar changes from the complete declarations for compiler projection."""
    left=E.fromstring(source)[0].find(export.Q+'Properties')
    right=E.fromstring(target)[0].find(export.Q+'Properties')
    if left is None or right is None:return {}
    normalize=native_configuration_reader.normalize_text_property
    result={}
    for name in sorted(native_configuration_reader.TEXT_PROPERTY_NAMES):
        old=left.findall(export.Q+name)
        new=right.findall(export.Q+name)
        if any(len(nodes)>1 or any(node.attrib or len(node) for node in nodes) for nodes in (old,new)):
            continue
        before=normalize(old[0].text or '') if old else ''
        after=normalize(new[0].text or '') if new else ''
        if before!=after:
            result[name]=dict(before=before,after=after)
    return result


def compile_complete_text_properties(compiler,source,output,platform,root,properties):
    data=dict(root_id=root,objects={root:{}})
    original=cf_records.read_records(source,{root,'versions'})
    compiled=compile_root_property_records(compiler,data,original[root],platform,text_properties=properties)
    body=native_collections.transplant_text_properties(original[root],compiled[root],root,platform,properties,
                                                        compiler_projection=True)
    versions=updated_record_versions(original['versions'],compiled['versions'],{root})
    cf_records.replace_records(source,output,{root:body,'versions':versions},file_backed=True)


def context(data,frozen,bodies,inputs,source,platform,changes,*,owners,preserve_classes,streams=(),added_streams=None,carried_collections=None,project_subsystems=False,external_functions=None,default_roles=None):
    """Build with complete changed registrations while leaving other groups as context."""
    from crs_tools.changes.native_owner_paths import opaque_root_routes
    from crs_tools.changes import partial_home_page
    from crs_tools.changes import bootstrap_ancestors

    data,inputs,home_forms=partial_home_page.compiler_inputs(data,inputs,source,platform)
    data,inputs,ancestors=bootstrap_ancestors.subsystem_context(data,source,platform,set(bodies)|set(owners or ()),inputs)
    root=data['root_id'];body=cf_records.read_records(source,{root})[root]
    inherited=default_roles if default_roles and not default_roles.get('explicit') else None
    virtual,files=compiler_inputs(data,body,platform,inputs,changes,default_roles=inherited)
    required=set(owners or ())
    required.update(oid for entry in changes.values() for oid in entry['after'] if data['objects'][oid]['definition'])
    routes={**opaque_root_routes(data),**(added_streams or {})}
    project_subsystems=project_subsystems or any(routes[key]['codec'] in ('CommandInterface','StandaloneContent') for key in streams)
    result,manifest=bootstrap_context.build(virtual,frozen,bodies,files,owners=required,preserve_classes=preserve_classes,
        project_subsystems=project_subsystems,carried_collections=carried_collections,source=source,platform=platform,
        external_functions=external_functions)
    if home_forms:manifest['native_home_page_forms']=home_forms
    if ancestors:manifest['native_subsystem_ancestors']=ancestors
    return result,manifest
