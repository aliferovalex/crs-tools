"""Discover stored-object lifecycle changes from complete materialized owners.

Sparse absence is never deletion. Every new declaration must be registered at
its schema-derived path; removals originate in an edited parent's child list.
This is a local compiler plan, not repository metadata or write authorization.
"""
from frozen_inputs import frozen_bytes, relative as relative_path
import copy
from pathlib import PurePosixPath

from compiled_graph import named_inline_replacements
import configuration_export as export
import metadata_structure
import native_streams
import partial_exchange_content
import partial_form_files
import partial_resource_files
import partial_vendor_support
import repository_cache
import root_registration_edits
import standalone_exchange
import xml_compare
import xml_namespaces


def compilation_bodies(data,frozen,structure,*,withheld=()):
    """One source of body selection for compilation and packet verification."""
    plan=structure['plan'];selected=set(plan['object_ids'])
    if root_registration_edits.has_edits(plan) or plan.get('opaque_root_streams'):selected.discard(data['root_id'])
    selected.difference_update(opaque_resource_owners(plan))
    selected.difference_update(withheld)
    if not (plan.get('resource_lifecycle') or plan.get('command_interface_context')
            or plan.get('role_rights_context') or plan.get('exchange_plan_target_context')):return selected
    import partial_compilation
    required=selected&(set(plan['new_ids'])|set(plan.get('relocated_objects',{}))|set(plan['owner_ids'])
                       |set(plan.get('stationary_content_retargets',{}))|set(plan.get('stationary_type_retargets',{})))
    return required|partial_compilation.bootstrap_bodies(data,frozen,selected-required,structure['files'])


def external_function_context(data,frozen,structure,bodies,source,platform):
    """Derive the same retention plan before compiling and before binding."""
    plan=structure['plan']
    existing=set(bodies)-set(plan['new_ids'])-plan.get('relocated_objects',{}).keys()
    owners={oid for oid in existing if (data['objects'][oid]['definition'] or {}).get('kind')=='ExternalDataSource'}
    if not owners:return {}
    import bootstrap_context,cf_records,opaque_root_removals

    removed=set(plan['removed_ids'])
    opaque=set(plan.get('opaque_root_removal_ids',()))
    reference_owners=(set(plan['object_ids'])|removed)-set(plan['new_ids'])-opaque
    if opaque:
        proof=opaque_root_removals.prove(data,cf_records.read_records(source,opaque),opaque,platform)
        removed.update(key for row in proof.values() for key in row['generated'])
    return bootstrap_context.plan_external_functions(data,frozen,owners,structure['files'],source,
        reference_owners=reference_owners,removed=removed)


def compilation_inputs(data,frozen,structure,bodies,*,withheld=()):
    """Provide the same temporary inputs during compilation and binding."""
    plan=structure['plan'];files=structure['files']
    lifecycle=plan.get('resource_lifecycle')
    if lifecycle:files=partial_resource_files.bootstrap_files(data,frozen,files,lifecycle)
    control=partial_resource_files.root_control_paths(plan)|plan.get('carried_exports',{}).keys()
    control.update(row['path'] for row in plan.get('empty_template_moves',{}).values())
    control.update(row['path'] for row in plan.get('retained_root_resources',{}).values())
    opaque_owners=opaque_resource_owners(plan)
    if opaque_owners:
        control.update(name for name,row in plan['submitted_files'].items() if set(row['owner_ids'])&opaque_owners)
    exchange=plan.get('standalone_exchange')
    if exchange and exchange.get('retained'):control.add(standalone_exchange.PATH)
    inputs={name:raw for name,raw in files.items() if name not in control}
    inputs.update((row['path'],files[row['path']]) for row in plan.get('opaque_index_streams',{}).values())
    inputs.update((row['path'],files[row['path']]) for row in compiler_resource_routes(plan).values())
    if commands:=plan.get('command_interface_context'):
        import partial_command_interfaces

        for row in commands.values():
            path=row['path']
            if row.get('opaque'):
                inputs[path]=partial_command_interfaces.compiler_input(files[path],row['after'])
                continue
            inputs[path]=partial_command_interfaces.compiler_input(inputs[path],row['after'])
            owner=row['owner_id']
            definition=data['objects'].get(owner,{}).get('definition')
            if definition and definition['kind']=='Subsystem' and owner not in bodies:
                inputs.pop(definition['path'],None)
    if content:=plan.get('subsystem_content_context'):
        import partial_subsystem_content

        inputs=partial_subsystem_content.compiler_inputs(inputs,content)
        # The final image retains an unchanged interface from the source CF.
        # Its readable references need no temporary compilation context.
        for key in partial_subsystem_content.interface_keys(content):
            entry=data['entries'].get(key)
            for path in entry['outputs'] if entry else ():
                if path in inputs and plan['submitted_files'][path]['sha256']==data['files'][path]['sha256']:
                    inputs.pop(path)
    if exchange and not exchange.get('retained'):
        name=standalone_exchange.PATH
        inputs[name]=standalone_exchange.project(inputs[name],exchange)
    for path in withheld:inputs.pop(path,None)
    return inputs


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


def relocated_content_edit(kind,old,final):
    import xml_metadata_references

    def profile(raw):
        text=raw.decode('utf-8-sig')
        if kind!='Subsystem':return None,xml_metadata_references.read(text)
        tree,scopes=xml_namespaces.parse(text)
        properties=tree[0].find(export.Q+'Properties')
        fields=properties.findall(export.Q+'Content')
        if not fields:return None,xml_metadata_references.read(text)
        if len(fields)!=1:raise ValueError('Relocated subsystem has duplicate Content')
        field=fields[0];value=xml_compare.canonical(field,scopes)
        properties.remove(field)
        return value,xml_metadata_references.read(xml_namespaces.render(tree,text,scopes))

    before,source_refs=profile(old)
    after,target_refs=profile(final)
    if source_refs!=target_refs:raise ValueError('Relocated declaration edit needs unchanged references outside Subsystem Content')
    return before!=after


def branch_content_names(raw):
    import partial_subsystem_content

    return partial_subsystem_content.positions(raw).keys()


def stored_qualified_name(objects,root,oid):
    parts=[];seen=set()
    while oid!=root:
        if oid in seen:raise ValueError('Cyclic metadata reference ownership: '+oid)
        seen.add(oid)
        row=objects.get(oid,{})
        definition=row.get('definition')
        if definition is None:return None
        parts.append(definition['kind']+'.'+definition['name'])
        oid=row['parent_id']
    return '.'.join(reversed(parts))


def branch_target_replacements(data,targets,definitions,candidates):
    result={}
    for oid in sorted(candidates):
        path=targets[oid]['definition']['path']
        previous=definitions.get(path)
        if previous is None or previous==oid:continue
        name=stored_qualified_name(data['objects'],data['root_id'],previous)
        if name and name==stored_qualified_name(targets,data['root_id'],oid):result[previous]=(oid,name)
    return result


def inline_target_replacements(data,targets,prior):
    """Match retired inline UUIDs within a surviving owner."""
    objects = data['objects']
    result = {}
    for oid in objects.keys() & targets.keys():
        old,new = prior(oid),targets[oid]
        if old['path'] != new['path'] or old['name'] != new['name']:
            continue
        scope = stored_qualified_name(objects,data['root_id'],oid)
        if scope:
            result.update((retired,(created,qualified,oid))
                          for retired,(created,qualified) in named_inline_replacements(old,new,scope).items())
    return result


def replacement_references(stored,inline,prior,targets):
    references={**stored,**{old:(new,qualified) for old,(new,qualified,_) in inline.items()}}
    for old,(new,qualified) in stored.items():
        references.update(named_inline_replacements(prior(old),targets[new],qualified))
    return references


def stationary_declarations(data,snapshot,excluded):
    for oid, row in data['objects'].items():
        definition = row['definition']
        if oid in excluded or definition is None:
            continue
        path = definition['path']
        saved = data['files'][path]
        if path not in snapshot or snapshot[path]['sha256'] == saved['sha256']:
            yield oid,path,saved


def stationary_native_references(body,candidates,replacements,replaced_types,*,kind):
    import native_metadata
    import native_object_reader
    import native_picture
    from compiled_dependencies import UUID_BYTES
    from metadata_type_references import type_ids

    if not any(match[0].lower() in candidates for match in UUID_BYTES.finditer(body)):
        return set(),set(),None,None
    nodes = native_metadata.Parser(body.decode('utf-8-sig')).documents()
    links = replacements.keys() & native_object_reader.metadata_reference_counts(nodes,kind=kind).keys() if replacements else set()
    handler = native_object_reader.method_handler(nodes,kind) if replacements else None
    types = replaced_types & type_ids(nodes) if replaced_types else set()
    picture = native_picture.uuid_reference(nodes,kind) if replacements else None
    picture_id = picture[0] if picture and picture[0] in replacements else None
    return links,types,handler,picture_id


def common_picture_name(raw):
    import native_picture
    from xml.etree import ElementTree as ET

    root=ET.fromstring(raw)
    if len(root)==1:
        label=native_picture.reference_label(root[0])
        if label.startswith('CommonPicture.'):
            return label
    return None


def stationary_xml_references(raw,old_links,old_types,replacements,aliases,*,handler=None,picture=None,kind=None):
    from xml_metadata_references import read as xml_references, replacement_names

    names,type_names = xml_references(raw.decode('utf-8-sig'))
    owners = replacement_names(names,style_items=kind=='PaletteColor')
    references = {old:replacements[old][0] for old in old_links if replacements[old][1] in owners}
    if handler and handler[0] in old_links:
        module,method = handler
        replacement,name = replacements[module]
        if (name+'.'+method,'MDMethodRef') in names:
            references[module] = replacement
    if picture and common_picture_name(raw)==replacements[picture][1]:
        references[picture]=replacements[picture][0]
    types = {old:new for alias,(old,new) in aliases.items() if old in old_types and alias in type_names}
    return references,types


def stationary_declaration_retargets(data,frozen,snapshot,source,replacements,aliases,excluded):
    """Find unchanged declarations with replaced object, method or type references."""
    import cf_records
    replaced_types = {old for old,_ in aliases.values()}
    candidates = {oid.encode('ascii') for oid in replacements.keys()|replaced_types}
    references,types = {},{}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid,path,saved in stationary_declarations(data,snapshot,excluded):
            body = read(oid)[1]
            kind = data['objects'][oid]['definition']['kind']
            old_links,old_types,handler,picture = stationary_native_references(body,candidates,replacements,replaced_types,kind=kind)
            if not (old_links or old_types or picture):
                continue
            raw = frozen_bytes(frozen,path,saved)
            bound,type_bound = stationary_xml_references(raw,old_links,old_types,replacements,aliases,
                                                       handler=handler,picture=picture,kind=kind)
            if bound:
                references[oid] = path,raw,bound
            if type_bound:
                types[oid] = path,raw,type_bound
    return references,types


def verify_stationary_content(retargets,before,after,objects=None,files=None):
    """Confirm typed references before using the compiled body for a packet."""
    import native_metadata
    import native_object_reader
    import native_picture

    for oid, bindings in retargets.items():
        definition=objects[oid]['definition'] if objects is not None else None
        kind=definition['kind'] if definition else None
        prior = native_metadata.Parser(before[oid].decode('utf-8-sig')).documents()
        compiled = native_metadata.Parser(after[oid].decode('utf-8-sig')).documents()
        handler = native_object_reader.method_handler(prior,kind)
        if handler:
            module,method = handler
            if native_object_reader.method_handler(compiled,kind) != (bindings.get(module,module),method):
                raise ValueError('Compiled declaration did not bind its replacement handler: ' + oid)
        expected = native_object_reader.metadata_reference_counts(prior,kind=kind)
        target = native_object_reader.metadata_reference_counts(compiled,kind=kind)
        picture=native_picture.uuid_reference(prior,kind)
        if picture and picture[0] in bindings and files is not None and common_picture_name(files[definition['path']]):
            old,token=picture
            new=bindings[old]
            token.value=new
            if native_metadata.render(native_picture.declaration_field(prior,kind))!=native_metadata.render(
                    native_picture.declaration_field(compiled,kind)):
                raise ValueError('Compiled declaration did not preserve its rebound picture: '+oid)
            expected[old]+=1
            target[new]+=1
        for old, new in bindings.items():
            count = expected.pop(old, 0)
            if not count:
                raise ValueError('Compiled declaration did not bind its replacement metadata references: ' + oid)
            expected[new] += count
        if expected != target:
            raise ValueError('Compiled declaration did not bind its replacement metadata references: ' + oid)


def replacement_type_aliases(replacements,inline_replacements,prior,target):
    """Match TypeIds by alias in the approved pairs of metadata owners."""
    from compiled_dependencies import generated_owners
    from compiled_graph import generated_type_aliases

    aliases = {}
    def add(source,destination,features=None):
        before = generated_type_aliases(source)
        after = generated_type_aliases(destination)
        if features is not None:
            old_owners = {value:oid for oid,values in generated_owners(source).items() for value in values}
            new_owners = {value:oid for oid,values in generated_owners(destination).items() for value in values}
        for alias in before.keys() & after.keys():
            old,new = before[alias],after[alias]
            if old == new:
                continue
            if features is not None:
                owner = old_owners.get(old)
                if owner not in features or features[owner] != new_owners.get(new):
                    continue
            if alias in aliases:
                raise ValueError('Ambiguous replacement of generated type: '+alias)
            aliases[alias] = old,new

    for old,(new,_) in replacements.items():
        add(prior(old),target[new])
    by_owner = {}
    for old,(new,_,owner) in inline_replacements.items():
        by_owner.setdefault(owner,{})[old] = new
    for owner,features in by_owner.items():
        add(prior(owner),target[owner],features)
    return aliases


def verify_type_retarget(key,bindings,before,after):
    from metadata_type_references import type_ids

    source = type_ids(before)
    target = type_ids(after)
    if not bindings.keys() <= source or target != ((source-bindings.keys())|set(bindings.values())):
        raise ValueError('Compiled record did not bind its replacement generated types: '+key)


def verify_stationary_types(retargets,before,after):
    import native_metadata

    for oid,bindings in retargets.items():
        original = native_metadata.Parser(before[oid].decode('utf-8-sig')).documents()
        compiled = native_metadata.Parser(after[oid].decode('utf-8-sig')).documents()
        verify_type_retarget(oid,bindings,original,compiled)


def branch_bootstrap_inputs(structure,frozen,source,platform):
    """Compile relocated Content in the final tree with the original child lists."""
    import bootstrap_context
    import partial_subsystem_content

    plan=structure['plan'];data=structure['data'];submitted=structure['files']
    bodies=set(plan['branch_content_edits'])
    paths={oid:plan['relocated_objects'][oid]['before']['path'] for oid in bodies}
    definitions=(data['objects'][oid]['definition'] for oid in bodies|set(plan['object_ids']))
    files={row['path']:submitted[row['path']] for row in definitions if row and row['path'] in submitted}
    files=partial_subsystem_content.compiler_inputs(files,plan.get('subsystem_content_context',{}))
    files,context=bootstrap_context.build_for_cf(data,frozen,bodies,files,source,platform,owners=bodies,
        preserve_children=bodies,preserve_source_paths=paths)
    return bodies,files,context


def branch_named_snapshot_ids(structure):
    """Select known top-level candidates for the preliminary read plan."""
    import xml_metadata_references

    plan=structure['plan'];data=structure['data'];root=data['root_id']
    wanted=set()
    for oid in plan['branch_content_edits']:
        raw=structure['files'][plan['branch_edits'][oid]]
        references,_=xml_metadata_references.read(raw.decode('utf-8-sig'))
        wanted.update('.'.join(name.split('.')[:2]) for name,_ in references)
    return {oid for oid,row in data['objects'].items() if row['parent_id']==root and row['definition']
            and row['definition']['kind']+'.'+row['definition']['name'] in wanted}-set(plan['new_ids'])


def verify_relocated_body(oid,kind,old,final,proof,*,reference_targets=(),retargets=None):
    from compiled_graph import common_identity
    from compiled_metadata import guid_counts
    from metadata_identifiers import value_type_id
    from metadata_type_references import type_ids
    from native_metadata import Parser,ZERO
    from native_object_reader import metadata_reference_counts,stored_collections

    source=Parser(old.decode('utf-8-sig')).documents()
    target=Parser(final.decode('utf-8-sig')).documents()
    if old==final and not reference_targets:
        raise ValueError('Compiler did not change the relocated declaration body: '+oid)
    common_identity(target,oid,proof['name'])
    classes=proof['children'].values()
    def delta(left,right):
        return {key:right[key]-left[key] for key in left.keys()|right.keys() if left[key]!=right[key]}

    links={}
    if reference_targets:
        source_links=metadata_reference_counts(source);target_links=metadata_reference_counts(target)
        if any(not source_links[old] or not target_links[new] for old,new in (retargets or {}).items()):
            raise ValueError('Relocated subsystem did not bind its replacement Content reference: '+oid)
        links=delta(source_links,target_links)
        marker_delta=sum(links.values())
        links.pop(ZERO,None)
        if links.keys()-reference_targets:
            raise ValueError('Relocated subsystem contains an unverified metadata reference: '+oid)
        if marker_delta:links[value_type_id('MDObjectRef')]=marker_delta
    if (delta(guid_counts(source),guid_counts(target))!=links or type_ids(source)!=type_ids(target)
            or stored_collections(source,kind,classes)!=stored_collections(target,kind,classes)):
        raise ValueError('Compiler changed links, identities or collections outside the verified relocated declaration: '+oid)


def carried_positions(plan):
    positions=root_registration_edits.carried_positions(plan['root_registrations'],plan['carried_root_members']) if plan.get('carried_root_members') else {}
    for collections in plan.get('carried_collections',{}).values():
        for row in collections.values():
            before={child:pos for pos,child in enumerate(row['before'])}
            after={child:pos for pos,child in enumerate(row['after'])}
            positions.update((child,(before[child],after[child])) for child in row['omitted'])
    return positions


def carried_position_ids(plan):
    return {child for child,(old,new) in carried_positions(plan).items() if old!=new}


def stored_path(owner_kind,owner_path,kind,name):
    if not name or name in ('.','..') or any(c in name for c in '/\\:'):
        raise ValueError('Invalid partial stored child name')
    prefix='' if owner_kind=='Configuration' else str(PurePosixPath(owner_path).with_suffix(''))+'/'
    return relative_path(prefix+export.folder(kind)+'/'+name+'.xml')


def child_paths(node,path):
    profile=metadata_structure.profile(node.tag.removeprefix(export.Q))
    rules={row['xml_name']:row for row in profile['collections']}
    children=node.find(export.Q+'ChildObjects');found={}
    for child in (() if children is None else children):
        kind=child.tag.removeprefix(export.Q);rule=rules.get(kind)
        if child.tag!=export.Q+kind or rule is None:raise ValueError('Unknown partial child collection')
        if rule['storage']!='stored_name':continue
        name=child.text or '';pair=(kind,name)
        if child.attrib or len(child) or pair in found:
            raise ValueError('Invalid or duplicate partial stored child')
        target=stored_path(profile['xml_name'],path,kind,name)
        found[pair]=(target,rule)
    return found


def discover_with_retargets(data, frozen, working, snapshot, *, source, platform,
                            declaration_pass=None, unchanged_declarations=None, **options):
    """Use one selection rule for initial CF planning and independent review."""
    reader = declaration_pass or partial_resource_files.DeclarationPass(data, frozen, working)
    options.update(source=source, platform=platform, declaration_pass=reader,
                   unchanged_declarations=unchanged_declarations)
    result = discover(data, frozen, working, snapshot, **options)
    paths = snapshot
    if unchanged_declarations:
        paths = {name:row for name,row in snapshot.items() if name not in unchanged_declarations}
    dependent, roots = partial_resource_files.retargeted_owners(
        data, frozen, working, paths, result, source, platform, declaration_pass=reader)
    if roots or dependent and (result is None or not dependent <= set(result['plan']['object_ids'])):
        result = discover(data, frozen, working, snapshot, additional_owners=dependent,
                          root_retargets=roots, **options)
    return result


def displaced_outputs(files,removed,moves):
    """Release only destinations whose sole old owner retires and whose source survives."""
    displaced=set()
    if not removed:return displaced
    for source,path in moves.items():
        if path not in files:continue
        previous=files[path]['owner_ids']
        if removed.isdisjoint(previous):continue
        incoming=files[source]['owner_ids']
        if len(previous)!=1 or len(incoming)!=1 or incoming[0] in removed or path in displaced:
            raise ValueError('Ambiguous ownership of a relocated partial file: '+path)
        displaced.add(path)
    return displaced


def record_reoccupied_paths(proof,files,reoccupied):
    """Include verified owner replacements also when addressed reads finish after discovery."""
    submitted=proof['submitted_files']
    if proof['removed_ids'] and proof['new_ids']:
        def bindings(rows):
            for name in submitted:
                if name in rows and len(rows[name]['owner_ids'])==1:
                    yield rows[name]['owner_ids'][0],name
        reoccupied.update(export.replaced_object_paths(
            proof['removed_ids'],proof['new_ids'],bindings(files),bindings(submitted)))
    if reoccupied:
        proof['reoccupied_paths']=sorted(reoccupied)
        if replaced:=sorted(reoccupied-set(proof.get('renamed_paths',{}).values())):
            proof['replaced_paths']=replaced


class _Declarations:
    """One discovery pass. Keep frozen UUIDs separate from submitted paths."""

    def __init__(self, data, frozen, working, snapshot):
        self.data = data
        self.frozen = frozen
        self.working = working
        self.snapshot = snapshot
        self.definitions = {row['definition']['path']: oid for oid, row in data['objects'].items()
                            if row['definition']}
        self.original = {}
        self.target = {}
        self.by_path = {}
        self.frozen_parents = {}

    def read(self, path, *, source=False):
        from compiled_graph import identifier

        base, rows = (self.frozen, self.data['files']) if source else (self.working, self.snapshot)
        raw = frozen_bytes(base, path, rows[path])
        text = raw.decode('utf-8-sig')
        xml_compare.document(text)
        root, _ = xml_namespaces.parse(text)
        if root.tag != export.Q + 'MetaDataObject':
            return None
        if len(root) != 1:
            raise ValueError('Invalid partial metadata wrapper')
        node = root[0]
        oid = node.get('uuid')
        if not oid or identifier(oid) != oid:
            raise ValueError('Invalid partial metadata identity')
        kind = node.tag.removeprefix(export.Q)
        metadata_structure.profile(kind)
        name = node.findtext(export.Q + 'Properties/' + export.Q + 'Name')
        if not name or name in ('.', '..') or any(c in name for c in '/\\:'):
            raise ValueError('Invalid partial metadata name')
        return dict(id=oid, kind=kind, name=name, path=path, node=node, raw=raw)

    def prior(self, oid):
        if oid not in self.original:
            definition = self.data['objects'][oid]['definition']
            if definition is None:
                raise ValueError('Required partial source declaration is unavailable: ' + oid)
            row = self.read(definition['path'], source=True)
            if row['id'] != oid:
                raise ValueError('Frozen partial metadata UUID changed')
            self.original[oid] = row
        return self.original[oid]

    def remember(self, row):
        oid = row['id']
        if oid in self.target:
            raise ValueError('Duplicate partial metadata UUID')
        if oid in self.data['objects'] and row['kind'] != self.prior(oid)['kind']:
            raise ValueError('Partial metadata cannot change class')
        self.target[oid] = row
        self.by_path[row['path']] = row

    def collect(self, include_content, additional, unchanged):
        deferred = []
        files = self.data['files']
        for name, row in self.snapshot.items():
            if not xml_compare.xml_source_file(name) or name == 'ConfigDumpInfo.xml':
                continue
            if name in files:
                if name not in self.definitions:
                    continue
                if (not include_content and row['sha256'] == files[name]['sha256']
                        and self.definitions[name] not in additional):
                    continue
            item = self.read(name)
            if item is None:
                continue
            if (include_content and item['id'] == self.definitions.get(name)
                    and xml_compare.file_equal(name, self.prior(item['id'])['raw'], item['raw'])):
                deferred.append(item)
            else:
                self.remember(item)
        # A submitted move supersedes an unchanged copy at the old path.
        for item in deferred:
            if item['id'] not in self.target:
                self.remember(item)
        for path in unchanged:
            oid = self.definitions[path]
            if oid in additional and oid not in self.target:
                self.remember(self.prior(oid))
        missing = additional - self.target.keys()
        if missing and not include_content:
            owners = partial_resource_files.resource_source_declarations(
                self.data, self.frozen, self.snapshot, self.definitions, self.target)
            for oid in sorted(missing & owners.keys()):
                self.remember(self.prior(oid))

    def materialized(self, oid, *, allow_frozen=False):
        if oid in self.target:
            return self.target[oid]
        old = self.prior(oid)
        name = old['path']
        if name in self.snapshot:
            row = self.read(name)
        elif allow_frozen:
            row = old
            self.frozen_parents[name] = (oid, row['raw'])
        else:
            raise ValueError('Materialize the whole partial parent for rename/registration: ' + name)
        if row is None or row['id'] != oid:
            raise ValueError('Missing partial target parent declaration')
        self.remember(row)
        return row


def discover(data,frozen,working,snapshot,*,include_content=False,resource_files=None,replaced_files=(),excluded_files=(),renamed_files=None,reoccupied=(),additional_owners=(),root_edit=None,root_retargets=None,source=None,platform=None,unchanged_declarations=None,unchanged_resources=None,read_source=None,external_resource_donor=False,unprojected=None,declaration_pass=None):
    """Diff stored UUIDs through schema registrations, including renamed paths.

    The parent UUID and class are invariant. An unchanged obsolete source copy
    may remain in a sparse workspace; only the registered whole target is used.
    Addressed callers may include ordinary submitted owners in this same plan;
    CF-backed callers keep the structural-only discovery contract by default.
    """
    unchanged_declarations=unchanged_declarations or {}
    if unchanged_declarations:snapshot={name:row for name,row in snapshot.items() if name not in unchanged_declarations}
    submitted_folders=None
    def branch_submitted(path):
        nonlocal submitted_folders
        if submitted_folders is None:
            submitted_folders=set()
            for name in snapshot:
                parts=name.split('/')
                submitted_folders.update('/'.join(parts[:index]) for index in range(1,len(parts)))
        return path in snapshot or path[:-4] in submitted_folders
    support=partial_vendor_support.submitted_change(data,working,snapshot,frozen=frozen)
    if support is None:
        snapshot={name:row for name,row in snapshot.items() if name not in data.get('vendor_support',{})}
    support_delta=support['delta'] if support else None
    support_lifecycle=bool(support_delta and (support_delta['added'] or support_delta['removed'] or support_delta.get('renamed')))
    if support_lifecycle and include_content:
        raise ValueError('Vendor support inventory changes require a full or partial configuration baseline')
    compound=None;resources=None;root_added={};root_removed={};module_removed={};resource_control=None;standalone=False;additional=set(additional_owners)
    explicitly_removed_files=set()
    new_help={};command_interface_context={};template_changes=[];index_routes={};exchange_content_routes={}
    exchange_owners=set()
    if not include_content:
        import opaque_help
        import opaque_indexes
        import opaque_templates
        import partial_command_interfaces

        resource_control,requested=partial_resource_files.resource_removal_requests(snapshot,working)
        module_requests=partial_resource_files.nonroot_module_requests(requested)
        root_plan=partial_resource_files.root_resource_plan(resource_control,
            {name:version for name,version in requested.items() if name not in module_requests})
        _,root_removed=partial_resource_files.root_resource_removals(data,snapshot,working,plan=root_plan)
        module_removed=partial_resource_files.standalone_module_removals(data,snapshot,module_requests,source,platform)
        explicitly_removed_files={name for key in root_removed.keys()|module_removed.keys() for name in data['entries'][key]['outputs']}
        if resource_control is not None:
            snapshot={name:row for name,row in snapshot.items()
                      if name!=partial_resource_files.ROOT_RESOURCE_PLAN and name not in explicitly_removed_files}
        if source is not None:
            template_changes,equivalent=opaque_templates.stationary_changes(data,frozen,working,snapshot,source,platform)
            if equivalent:snapshot={name:row for name,row in snapshot.items() if name not in equivalent}
        index_routes=opaque_indexes.routes(data,frozen,working,snapshot,source,platform)
        exchange_content_routes=partial_resource_files.edited_exchange_content(data,frozen,working,snapshot,source,platform)
        exchange_owners=partial_exchange_content.edited_owners(data,frozen,working,snapshot,source,platform)
        additional.update(exchange_owners)
        root_added=partial_resource_files.new_root_resource_routes(data,snapshot,source,platform)
        new_help=opaque_help.new_routes(data,snapshot,source,platform)
        opaque_interfaces_found=partial_command_interfaces.opaque_routes(data,snapshot,source,platform)
        standalone=partial_resource_files.needs_standalone_plan(data,frozen,working,snapshot)
    declarations = _Declarations(data, frozen, working, snapshot)
    declarations.collect(include_content, additional, unchanged_declarations)
    definitions, target, by_path = declarations.definitions, declarations.target, declarations.by_path
    prior = declarations.prior
    role_rights_context={}
    if not include_content:
        import partial_role_rights

        role_rights_context=partial_role_rights.routes(data,frozen,working,snapshot,source,platform,target,
                                                     unprojected=unprojected)
    root=next(oid for oid,row in data['objects'].items() if row['parent_id']=='00000000-0000-0000-0000-000000000000')
    if 'Configuration.xml' in by_path and by_path['Configuration.xml']['id']!=root:raise ValueError('Cannot replace the partial configuration root')
    if root in target and target[root]['path']!='Configuration.xml':raise ValueError('Cannot relocate the partial configuration root')
    new_ids=set(target)-data['objects'].keys();parents=set();removed=set();new_rows={};relocated={};claims={};walked=set()
    opaque_removals=set();native_members={};carried_collections={};opaque_relocation_roots={}
    children_by_parent={}
    for child,entry in data['objects'].items():
        children_by_parent.setdefault(entry['parent_id'],{})[child]=entry['class_id']
    frozen_parents = declarations.frozen_parents
    materialized = declarations.materialized
    if support_lifecycle:
        _,list_key=partial_vendor_support.root_identity(materialized(root)['node'])
        if support['bindings'][partial_vendor_support.LIST_PATH]!=list_key:
            raise ValueError('Vendor support list changed native owner')
        resource_files=dict(resource_files or {})
        resource_files.update({name:dict(owner_id=root) for name in support['bindings']})
        renamed_files=dict(renamed_files or {})
        renamed_files.update({row['before']:row['after'] for row in support_delta.get('renamed',{}).values()})
    def relocate(row):
        oid=row['id'];old=prior(oid)
        if (row['path'],row['name'])!=(old['path'],old['name']):
            relocated[oid]=dict(before={key:old[key] for key in ('path','kind','name')},after={key:row[key] for key in ('path','kind','name')})
    def register(parent,pair,path,rule):
        row=by_path.get(path)
        if row is None:
            oid=definitions.get(path)
            if oid is not None and path in snapshot:row=materialized(oid)
        if row is None or row['kind']!=rule['item_type'] or row['name']!=pair[1]:
            raise ValueError('Missing or inconsistent new partial declaration: '+path)
        oid=row['id'];claim=(parent,path)
        if oid in claims:
            if claims[oid]!=claim:raise ValueError('Partial object has multiple parents or registrations')
            return oid
        claims[oid]=claim;row['parent_id']=parent
        if oid in data['objects']:
            if data['objects'][oid]['parent_id']!=parent:raise ValueError('Existing partial UUID cannot be recreated or moved to another parent: '+oid)
            relocate(row)
        else:
            new_rows[oid]=dict(parent_id=parent,class_id=rule.get('item_class_id'),local_version=None,
                definition={key:row[key] for key in ('path','kind','name')})
        walk(row)
        return oid
    def native_bodies(ids):
        if read_source is not None:return read_source(ids)
        import cf_records
        return cf_records.read_records(source,ids)
    def native_child(owner,pair,path,rule,registered):
        if (source is None and read_source is None) or not rule.get('item_class_id'):
            raise ValueError('Removed partial child has no verified source declaration: '+path)
        import native_collections
        oid=owner['id'];cls=rule['item_class_id']
        key=(oid,cls)
        if key not in native_members:
            body=native_bodies({oid})[oid]
            _,collections,_=native_collections.groups(body,oid,owner['kind'],platform,(cls,))
            members=collections.get(cls,[])
            registered_paths={p:source_path for p,(source_path,_) in registered.items() if p[0]==pair[0]}
            recorded={child:data['objects'][child]['definition']
                      for child,child_class in children_by_parent.get(oid,{}).items() if child_class==cls}
            if (len(members)!=len(registered_paths) or len(members)!=len(recorded) or set(members)!=recorded.keys()
                    or any(recorded[child] is not None and recorded[child]['path']!=source_path
                           for source_path,child in zip(registered_paths.values(),members))):
                raise ValueError('Native child collection differs from whole source owner: '+path)
            native_members[key]=dict(zip(registered_paths,members))
        child=native_members[key][pair]
        row=data['objects'].get(child)
        if row is None or (row['parent_id'],row['class_id'])!=(oid,cls):
            raise ValueError('Native child ownership differs from whole source owner: '+path)
        return child

    def walk(row):
        oid=row['id']
        if oid in walked:return
        walked.add(oid)
        old={} if oid in new_ids else child_paths(prior(oid)['node'],prior(oid)['path'])
        current=child_paths(row['node'],row['path'])
        def ordered(rows):
            groups={}
            for kind,name in rows:groups.setdefault(kind,[]).append(name)
            return groups
        before,after=ordered(old),ordered(current)
        changed={kind for kind in before.keys()|after.keys() if before.get(kind)!=after.get(kind)}
        old_ids={pair:definitions.get(path) for pair,(path,_) in old.items()}
        changed.update(pair[0] for pair,(path,_) in current.items()
                       if pair in old and path in by_path and by_path[path]['id']!=old_ids[pair])
        if oid not in new_ids and changed:parents.add(oid)
        moved_registrations={pair for pair,(path,_) in current.items()
                             if pair in old and old[pair][0]!=path and old_ids[pair] is None}
        if oid in relocated and (read_source is not None or source is not None):
            # A file at either path makes the branch an explicit edit.
            for pair,(path,rule) in current.items():
                if pair not in old:continue
                old_path=old[pair][0]
                if old_path==path or branch_submitted(old_path):continue
                if not branch_submitted(path):
                    moved_registrations.add(pair)
                elif not include_content and old_ids[pair] is not None and path not in snapshot:
                    # The submitted resource makes this an ordinary explicit edit.
                    # Reuse only the declaration of the same registered child.
                    child=native_child(row,pair,old_path,rule,old)
                    if child!=old_ids[pair]:
                        raise ValueError('Native child UUID differs from whole source owner: '+old_path)
                    original_child=prior(child)
                    declarations.remember(dict(original_child,path=path))
                    frozen_parents[path]=(child,original_child['raw'])
        opaque={}
        for pair,(path,rule) in old.items():
            if pair in moved_registrations or pair[0] in changed and old_ids[pair] is None:
                proven=native_child(row,pair,path,rule,old)
                if old_ids[pair] not in (None,proven):raise ValueError('Native child UUID differs from whole source owner: '+path)
                opaque[pair]=old_ids[pair]=proven
        kept={};displaced={}
        for pair,(path,rule) in current.items():
            old_path=old.get(pair,(None,None))[0];old_id=old_ids.get(pair)
            supplied=by_path.get(path)
            if pair in moved_registrations and supplied is None:
                kept[pair]=old_id
                opaque_relocation_roots[old_id]=(old_path,path)
                continue
            if old_path!=path or pair not in old or supplied is not None and supplied['id']!=old_id:
                child=register(oid,pair,path,rule);kept[pair]=child
                if old_id is not None and old_id!=child:displaced[pair]=old_id
            elif old_id is not None:kept[pair]=old_id
        for pair,(path,rule) in old.items():
            if pair in current:continue
            child=old_ids[pair]
            if child is None or data['objects'][child]['parent_id']!=oid:
                raise ValueError('Removed partial child has no verified source declaration: '+path)
            displaced[pair]=child
        retained=set(kept.values())
        removed.update(set(displaced.values())-retained)
        if not opaque:return
        import compiled_graph,native_metadata as native,opaque_root_removals
        bodies=native_bodies(set(opaque.values()))
        for pair,child in opaque.items():
            if child not in retained:
                proof=opaque_root_removals.prove(data,bodies,{child},platform)
                if proof[child]['name']!=pair[1]:raise ValueError('Native child name differs from whole source owner: '+old[pair][0])
                opaque_removals.add(child);continue
            compiled_graph.common_identity(native.Parser(bodies[child].decode('utf-8-sig')).documents(),child,pair[1])
            kind=pair[0];cls=old[pair][1]['item_class_id']
            groups=carried_collections.setdefault(oid,{})
            if cls not in groups:
                groups[cls]=dict(kind=kind,before=[old_ids[kind,name] for name in before[kind]],
                                 after=[kept[kind,name] for name in after[kind]],omitted={})
            groups[cls]['omitted'][child]=pair[1]
    root_renames={}
    def claim_root_rename(row):
        oid=row['id'];old=prior(oid);cls=data['objects'][oid]['class_id']
        prefix=export.folder(row['kind'])+'/'
        if (source is None and read_source is None or root_registration_edits.classes().get(row['kind'])!=cls
                or old['path']!=prefix+old['name']+'.xml' or row['path']!=prefix+row['name']+'.xml'
                or row['name']==old['name']):
            raise ValueError('Top-level rename requires a verified UUID and canonical name/path')
        claims[oid]=(root,row['path'])
        relocate(row);root_renames[oid]=relocated[oid]
        walk(row)

    explicit_removals=set()
    if root_edit:
        if root in target or data['objects'][root]['definition'] is not None:
            raise ValueError('Root collection plan requires an unavailable Configuration.xml')
        registrations=root_edit.collections;classes=root_registration_edits.classes()
        for kind,entry in registrations.items():
            rule=dict(item_type=kind,item_class_id=classes[kind])
            explicit_removals.update(set(entry['before'])-set(entry['after']))
            for oid in entry['after']:
                if oid in data['objects']:
                    source_row=data['objects'][oid]
                    if (source_row['parent_id'],source_row['class_id'])!=(root,classes[kind]):
                        raise ValueError('Existing root registration cannot change class or owner: '+oid)
                    if source_row['definition'] is None or oid not in target:continue
                    before=prior(oid)
                    row=target[oid]
                    if (row['path'],row['name'])!=(before['path'],before['name']):
                        claim_root_rename(row)
                    continue
                row=target.get(oid)
                if row is None:raise ValueError('Missing XML for new root registration: '+oid)
                path=export.folder(kind)+'/'+row['name']+'.xml'
                if row['path']!=path:raise ValueError('New root registration is outside its canonical XML path: '+row['path'])
                register(root,(kind,row['name']),path,rule)
        removed.update(explicit_removals)
        parents.add(root)
    # Claim each rename through its whole parent or a proven native branch.
    # An unavailable intermediate declaration cannot authorize independent edits.
    def hidden_ancestor(oid):
        seen=set()
        parent=data['objects'][oid]['parent_id']
        while parent!=root:
            if parent in seen:raise ValueError('Cyclic partial metadata ownership')
            seen.add(parent)
            entry=data['objects'][parent]
            if entry['definition'] is None:return True
            parent=entry['parent_id']
        return False

    deferred_moves=set()
    for oid,row in list(target.items()):
        if oid in data['objects']:
            parent=data['objects'][oid]['parent_id']
            if oid==root:relocate(row);walk(row)
            elif row['path']!=prior(oid)['path'] or row['name']!=prior(oid)['name']:
                if parent==root and data['objects'][root]['definition'] is None:
                    if oid not in root_renames:claim_root_rename(row)
                elif source is not None and hidden_ancestor(oid):deferred_moves.add(oid)
                else:materialized(parent)
            else:walk(row)
        elif row['path'] in definitions and oid not in claims:
            old=definitions[row['path']]
            parent=data['objects'][old]['parent_id']
            # The submitted owner resolves a same-path replacement even when
            # the displaced child's own declaration was never materialized.
            if parent in target:
                walk(target[parent])
                continue
            previous=prior(old)
            same_registration=(row['kind'],row['name'])==(previous['kind'],previous['name'])
            materialized(parent,allow_frozen=not include_content and same_registration)
    for oid,row in list(target.items()):
        if oid in data['objects'] and (oid==root or row['path']==prior(oid)['path'] and row['name']==prior(oid)['name']):walk(row)
    # A claim in a renamed sibling registration is survival, not deletion.
    removed.difference_update(claims)
    pending=list(removed)
    while pending:
        descendants=children_by_parent.get(pending.pop(),{}).keys()-removed
        removed.update(descendants)
        pending.extend(descendants)
    for oid,row in target.items():
        if (oid in data['objects'] and oid!=root and oid not in deferred_moves
                and (row['path'],row['name'])!=(prior(oid)['path'],prior(oid)['name']) and oid not in claims):
            raise ValueError('Partial stored-object rename needs a matching whole parent registration')
    if not include_content:
        # A registered child can be known only after walking its renamed owner.
        inherited_children = ((prior(oid), target[oid]) for oid in relocated
                              if target[oid]['path'] in frozen_parents)
        resources=partial_resource_files.lifecycle(data,frozen,working,snapshot,root_additions=root_added,
            inherited_children=inherited_children,declaration_pass=declaration_pass,
            root_removals=root_removed,module_removals=module_removed,new_help=new_help,
            interface_additions={key:row for key,row in opaque_interfaces_found.items() if key not in data['entries']})
        additions=resources['plan']['new_streams'] if resources else {}
        command_interface_context=partial_command_interfaces.routes(data,frozen,working,snapshot,source,platform,additions,opaque_interfaces_found)
        if resources:
            import object_resources
            reoccupied=object_resources.reoccupied_outputs(data,resources['resources'],moves=resources['renamed_paths'])
            reoccupied.update(displaced_outputs(data['files'],removed,resources['renamed_paths']))
        compound=partial_resource_files.resolve(data,frozen,snapshot,allow_unknown=True,reoccupied=reoccupied,
            **(dict(target_routes=resources['resources']['routes'],renamed_paths=resources['renamed_paths']) if resources else {}))
        resource_files=dict(resource_files or {})
        resource_files.update({name:dict(owner_id=data['entries'][key]['owner_id'],target_streams=[key])
                               for name,key in compound['bindings'].items()})
        replaced_files=set(replaced_files)|compound['omitted'].keys()
        if resources:
            resource_files.update(resources['files']);replaced_files.update(resources['replaced'])
            excluded_files=set(excluded_files)|resources['retired_files']
            renamed_files=dict(renamed_files or {},**resources.get('renamed_paths',{}))
        resource_files.update((row['path'],dict(owner_id=row['owner_id'])) for row in index_routes.values())
    if not target and resources is None and not support_lifecycle and not (
            root_edit or standalone or command_interface_context or role_rights_context or template_changes or index_routes
            or exchange_content_routes):
        if additional:raise ValueError('Dependent resource owner requires a whole surviving declaration')
        return None
    subsystem_content_context={};inline_command_renames={};frozen_interfaces={}
    if not include_content:
        import partial_subsystem_content

        subsystem_content_context=partial_subsystem_content.routes(data,source,platform,target,prior,relocated,new_rows)
        if source is not None:
            frozen_interfaces=dict(partial_command_interfaces.interface_routes(data,data['files'].keys()-snapshot.keys()))
            if frozen_interfaces:
                inline_command_renames=partial_command_interfaces.stationary_inline_renames(data,target,prior)
        created_interfaces=dict(partial_command_interfaces.created_owner_routes(
            {oid:target[oid] for oid in new_ids},snapshot))
        if created_interfaces:
            interface_snapshot={row['path']:snapshot[row['path']] for row in created_interfaces.values()}
            command_interface_context.update(partial_command_interfaces.routes(
                data,frozen,working,interface_snapshot,source,platform,created_interfaces))
    supplied_function_members={}
    native_form_edits=False
    default_assignments={}
    if source is not None and not include_content and not external_resource_donor:
        import external_form_creation

        edited_form_owners={data['objects'][oid]['parent_id'] for oid in removed|relocated.keys()}
        edited_form_owners.update(row['parent_id'] for row in new_rows.values())
        for oid in sorted((target.keys()&data['objects'].keys())-removed-edited_form_owners):
            row=target[oid]
            if row['kind'] not in external_form_creation.OWNERS or row['path']!=prior(oid)['path']:
                continue
            changes=external_form_creation.default_assignment_changes(row['path'],prior(oid)['raw'],row['raw'])
            if changes:
                default_assignments[oid]=changes
        parents.update(default_assignments)
    if external_resource_donor:
        import bootstrap_context
        import external_native_donor

        native_form_edits=external_native_donor.has_workspace_form_edits(data,snapshot)
        for oid,row in target.items():
            if row['kind']!='ExternalDataSource' or oid in removed:continue
            previous=prior(oid)['raw'] if oid in data['objects'] else None
            members=bootstrap_context.changed_external_function_members(previous,row['raw'],oid)
            if members:supplied_function_members[oid]=members
    lifecycle_needed=bool(parents or new_ids or relocated or deferred_moves or include_content or resources is not None
                          or support_lifecycle or standalone or additional_owners or command_interface_context or exchange_owners
                          or subsystem_content_context or role_rights_context or template_changes or index_routes or exchange_content_routes
                          or supplied_function_members or native_form_edits
                          or (inline_command_renames and any(row['owner_id'] in target for row in frozen_interfaces.values())))
    inline_replacements=inline_target_replacements(data,target,prior) if source is not None and not include_content else {}
    if not lifecycle_needed and not inline_replacements:return None
    if set(new_rows)!=new_ids:raise ValueError('Orphan new partial metadata declaration')
    for oid in removed:
        if data['objects'][oid]['definition'] is None and oid not in opaque_removals:
            if source is None:raise ValueError('Opaque removal requires the original CF: '+oid)
            opaque_removals.add(oid)
    if parents&removed or set(relocated)&removed:raise ValueError('Deleted partial owner has competing child edits')
    if resources and module_removed:
        for key,row in module_removed.items():
            if row['owner_id'] in removed:resources['plan']['removed_streams'].pop(key)
    if any(row['parent_id'] in removed for row in new_rows.values()):raise ValueError('New partial object has a deleted parent')
    if root_renames:
        if root_renames.keys()&(removed|explicit_removals):raise ValueError('Deleted root member cannot be renamed')
        root_renames=root_registration_edits.prove_renames(data,source,platform,root_renames,
            root_edit.collections if root_edit else {},new_rows,read_source=read_source)
    opaque_relocations={};opaque_form_declarations={};opaque_template_declarations={}
    carried_exports={};renamed_paths={};branch_edits={};branch_content_edits=set()
    frozen_branches={oid for oid in opaque_relocation_roots if data['objects'][oid]['definition'] is not None}
    if opaque_relocation_roots:
        import compiled_graph,metadata_identifiers,native_metadata as native,native_object_reader
        branch={};pending=list(opaque_relocation_roots)
        while pending:
            oid=pending.pop()
            if oid in branch or oid in removed or oid in parents or oid in claims:
                raise ValueError('Renamed native child branch has a competing declaration or removal: '+oid)
            branch[oid]=children_by_parent.get(oid,{})
            if oid in frozen_branches:
                frozen_branches.update(branch[oid])
            pending.extend(branch[oid])
        bodies=native_bodies(branch.keys())
        labels=metadata_identifiers.class_labels()
        paths=dict(opaque_relocation_roots);kinds={}
        for oid,children in branch.items():
            raw=bodies[oid]
            body=native.Parser(raw.decode('utf-8-sig')).documents()
            name=native.val(compiled_graph.common_identity(body,oid)[2])
            entry=data['objects'][oid];parent=entry['parent_id']
            label=labels.get(entry['class_id'])
            if label is None:raise ValueError('Unrecognized renamed child native class: '+oid)
            kind=kinds[oid]=native_streams.family(label)
            groups=native_object_reader.stored_collections(body,kind,children.values())
            if {child:cls for cls,members in groups.items() for child in members}!=children:
                raise ValueError('Renamed child native collection differs from coverage: '+oid)
            opaque_relocations[oid]=dict(name=name,parent_id=parent,children=children,
                                         body_sha256=repository_cache.digest(raw))
            if oid not in paths:
                paths[oid]=tuple(stored_path(kinds[parent],path,kind,name) for path in paths[parent])
            old_path,new_path=paths[oid]
            definition=entry['definition']
            if definition is None and kind in ('Form','CommonForm'):
                opaque_form_declarations[oid]=(kind,name,old_path,new_path)
            if definition is None and kind=='Template':
                opaque_template_declarations[oid]=(kind,name,old_path,new_path,raw)
            if definition is not None:
                if definition!=dict(path=old_path,kind=kind,name=name):
                    raise ValueError('Retained declaration differs from native child path: '+old_path)
                submitted=target.get(oid)
                if submitted is not None:
                    if submitted['path'] not in (old_path,new_path) or submitted['name']!=name:
                        raise ValueError('Invalid path or name of a relocated declaration: '+new_path)
                    original=prior(oid)
                    if not xml_compare.file_equal(new_path,original['raw'],submitted['raw']):
                        from partial_compilation import topology

                        if submitted['path']!=new_path or topology(original['node'])!=topology(submitted['node']):
                            raise ValueError('Relocated declaration edit needs unchanged structure: '+new_path)
                        if relocated_content_edit(kind,original['raw'],submitted['raw']):
                            branch_content_edits.add(oid)
                        branch_edits[oid]=new_path
                if old_path!=new_path:
                    relocated[oid]=dict(before=definition,after=dict(path=new_path,kind=kind,name=name))
            old_prefix=old_path[:-4]+'/'
            for key in entry['entries']:
                for output in data['entries'][key]['outputs']:
                    if output in explicitly_removed_files:continue
                    if key==oid and definition is not None and output==old_path:target_path=new_path
                    elif key!=oid and output.startswith(old_prefix):target_path=relative_path(new_path[:-4]+output[len(old_path)-4:])
                    else:raise ValueError('Cannot identify the exported file of a renamed native child: '+output)
                    if (data['entries'][key]['owner_id']!=oid or data['files'][output]['owner_ids']!=[oid]
                            or output in renamed_paths or target_path in carried_exports):
                        raise ValueError('Renamed native child file has ambiguous ownership: '+output)
                    renamed_paths[output]=target_path
                    carried_exports[target_path]=key
    if deferred_moves-opaque_relocations.keys():
        raise ValueError('Partial stored-object rename needs a matching whole parent registration')
    for name,row in data['files'].items():
        if name in explicitly_removed_files:continue
        destinations=set()
        for oid in row['owner_ids']:
            if oid not in relocated or oid in opaque_relocations:continue
            old=relocated[oid]['before']['path'];new=relocated[oid]['after']['path']
            if name==old:destinations.add(new)
            elif name.startswith(old[:-4]+'/'):destinations.add(new[:-4]+name[len(old)-4:])
            elif old==new:destinations.add(name)
            else:raise ValueError('Relocated partial file has no verified owner prefix: '+name)
        if len(destinations)>1:raise ValueError('Shared partial file has conflicting relocation paths')
        if destinations and next(iter(destinations))!=name:renamed_paths[name]=next(iter(destinations))
    for name,path in (renamed_files or {}).items():
        if name not in data['files']:raise ValueError('Relocated resource has no frozen source: '+name)
        path=relative_path(path)
        if renamed_paths.get(name) in carried_exports and path!=renamed_paths[name]:
            raise ValueError('Opaque child resource has competing rename paths: '+name)
        renamed_paths[name]=path
    displaced=displaced_outputs(data['files'],removed,renamed_paths)
    reoccupied=set(reoccupied)|displaced
    virtual=copy.deepcopy(data)
    virtual['objects']={oid:row for oid,row in virtual['objects'].items() if oid not in removed};virtual['objects'].update(new_rows)
    for oid,row in relocated.items():virtual['objects'][oid]['definition']=copy.deepcopy(row['after'])
    for entry in virtual['entries'].values():entry['outputs']=[renamed_paths.get(name,name) for name in entry['outputs']]
    for oid,row in new_rows.items():virtual['entries'][oid]=dict(owner_id=oid,status='supported',outputs=[row['definition']['path']],version=None)
    sources={}
    for name,row in data['files'].items():
        if name in reoccupied or removed&set(row['owner_ids']):continue
        path=renamed_paths.get(name,name)
        if path in sources:raise ValueError('Partial target file has multiple source paths')
        sources[path]=(name,row)
    prefixes=sorted(((row['definition']['path'][:-4]+'/',oid) for oid,row in new_rows.items()),reverse=True,key=lambda value:len(value[0]))
    def created_owner(name):
        if name in by_path and by_path[name]['id'] in new_ids:return by_path[name]['id']
        if resource_files and name in resource_files and resource_files[name].get('target_streams'):return resource_files[name]['owner_id']
        return next((oid for prefix,oid in prefixes if name.startswith(prefix)),None)
    retired={name for name in set(renamed_paths)-sources.keys() if created_owner(name) is None}
    for name,row in snapshot.items():
        old_file=data['files'].get(name)
        if old_file and name not in displaced and (name in retired or removed&set(old_file['owner_ids'])) and created_owner(name) is None and row['sha256']!=old_file['sha256']:
            before=frozen_bytes(frozen,name,old_file);after=(working/name).read_bytes()
            if repository_cache.digest(after)!=row['sha256'] or not xml_compare.file_equal(name,before,after):
                raise ValueError('Deleted or relocated partial object has competing local edits: '+name)
    selected=set(parents)|new_ids|(relocated.keys()-opaque_relocations.keys())
    index_owners={row['owner_id'] for row in index_routes.values()}
    if index_owners & (removed|opaque_relocations.keys()):
        raise ValueError('AdditionalIndexes edit conflicts with an owner relocation or removal')
    selected.update(index_owners)
    index_paths={row['path'] for row in index_routes.values()}
    if standalone:selected.add(root)
    if root_retargets:selected.add(root)
    if support_lifecycle:selected.add(root)
    if not additional<=target.keys()-new_ids-removed:raise ValueError('Dependent resource owner requires a whole surviving declaration')
    selected.update(additional)
    if resources:selected.update(row['owner_id'] for rows in resources['plan'].values() for row in rows.values())
    if compound:
        selected.update(data['entries'][key]['owner_id'] for key in set(compound['bindings'].values())|set(compound['omitted'].values()))
    if include_content:selected.update(target.keys()-removed-opaque_relocations.keys())
    optional_modules=partial_form_files.modules(virtual)
    selected.update(optional_modules[name][0] for name in snapshot if name in optional_modules and name not in sources)
    for name,row in snapshot.items():
        if name in sources and name!='ConfigDumpInfo.xml' and name not in carried_exports:
            old,old_file=sources[name]
            if name!=old or row['sha256']!=old_file['sha256']:selected.update(old_file['owner_ids'])
    expected={};file_owners={};branch_content_retargets={}
    stationary={}
    stationary_types={}
    form_types={};form_paths={};form_files={}
    resource_links={};resource_inputs={};native_subsystem_content={}
    replacements={}
    if carried_exports or (source is not None and not include_content and removed and new_ids):
        replacements=branch_target_replacements(data,virtual['objects'],definitions,new_ids|relocated.keys())
    if source is not None and not include_content:
        retired_replacements={old:value for old,value in replacements.items() if old in removed and value[0] in new_ids}
        excluded=removed|relocated.keys()
        inline_replacements={old:value for old,value in inline_replacements.items() if value[2] not in excluded}
        reference_replacements=replacement_references(retired_replacements,inline_replacements,prior,target)
        if reference_replacements:
            native_subsystem_content=partial_subsystem_content.native_retargets(
                data,source,platform,retired_replacements,excluded)
            aliases=replacement_type_aliases(retired_replacements,inline_replacements,prior,target)
            stationary,stationary_types=stationary_declaration_retargets(
                data,frozen,snapshot,source,reference_replacements,aliases,excluded)
            inferred_subsystems={oid:dict(path=path,kind='Subsystem',raw=raw)
                for oid,(path,raw,_) in stationary.items() if data['objects'][oid]['definition']['kind']=='Subsystem'}
            subsystem_content_context.update(partial_subsystem_content.routes(
                data,source,platform,inferred_subsystems,prior,relocated,new_rows,include_unchanged=True))
            renamed_forms={oid for oid,row in relocated.items() if oid not in opaque_relocations
                           and row['after']['kind'] in ('Form','CommonForm')}
            renamed_forms.update(oid for oid in opaque_relocations if data['objects'][oid]['definition'] is None)
            form_moves={old:new for old,new in renamed_paths.items()
                        if renamed_forms.intersection(data['files'][old]['owner_ids'])}
            form_types,form_paths,form_files=partial_form_files.replacement_retargets(
                data,frozen,working,snapshot,source,aliases,reference_replacements,excluded,
                renamed_paths=form_moves,carried_paths=carried_exports)
            removed_streams=resources['plan'].get('removed_streams',{}) if resources else {}
            excluded_streams=root_removed.keys()|removed_streams.keys()|set(compound['omitted'].values())
            resource_links,resource_inputs,carried_interfaces,carried_rights,carried_exchange=partial_resource_files.stationary_reference_retargets(
                data,frozen,snapshot,source,platform,reference_replacements,excluded,excluded_streams)
            command_interface_context.update(carried_interfaces)
            role_rights_context.update(carried_rights)
            exchange_content_routes.update(carried_exchange)
    command_interface_context={key:dict(row,after={name:proof for name,proof in row['after'].items()
        if proof['owner_id'] in virtual['objects']}) for key,row in command_interface_context.items()
        if row['owner_id'] in virtual['objects']}
    selected.update(row['owner_id'] for row in command_interface_context.values())
    role_rights_context={key:dict(row,after={name:proof for name,proof in row['after'].items()
        if proof['owner_id'] in virtual['objects']}) for key,row in role_rights_context.items()
        if row['owner_id'] in virtual['objects']}
    selected.update(row['owner_id'] for row in role_rights_context.values())
    exchange_content_routes={key:row for key,row in exchange_content_routes.items() if row['owner_id'] in virtual['objects']}
    selected.update(row['owner_id'] for row in exchange_content_routes.values())
    root_command_keys={key for key,row in command_interface_context.items() if row['owner_id']==root}
    scoped_routes=[row for row in (*command_interface_context.values(),*role_rights_context.values(),
                                  *exchange_content_routes.values()) if row.get('opaque')]
    scoped_paths={row['path'] for row in scoped_routes}
    scoped_owners={row['owner_id'] for row in scoped_routes}
    native_module_routes={key:row for key,row in module_removed.items()
                          if row['owner_id'] not in removed and data['objects'][row['owner_id']]['definition'] is None}
    native_module_owners={row['owner_id'] for row in native_module_routes.values()}
    scoped_owners.update(native_module_owners)
    subsystem_content_context={oid:dict(row,after={name:proof for name,proof in row['after'].items()
        if proof['owner_id'] in virtual['objects']}) for oid,row in subsystem_content_context.items()
        if oid in virtual['objects']}
    if not (lifecycle_needed or resource_links or stationary or stationary_types or form_types or form_paths
            or native_subsystem_content):return None
    frozen_declarations={**stationary,**stationary_types}
    predefined_inputs,predefined_retargets,predefined_bodies=(partial_resource_files.frozen_predefined_inputs(
        data,frozen,working,snapshot,source,platform,removed,relocated=relocated) if not include_content else ({},{},{}))
    inferred_owners=frozen_declarations.keys()|{row['owner_id']
        for row in (*form_types.values(),*form_paths.values(),*resource_links.values())}|{oid for oid,_ in predefined_inputs.values()}
    selected.update(inferred_owners|native_subsystem_content.keys())
    if not selected<=virtual['objects'].keys():raise ValueError('Partial structure changes have an unverified owner')
    surviving=selected-new_ids-relocated.keys()
    moved_inputs=relocated.keys()-opaque_relocations.keys() if not include_content else set()
    represented=surviving|moved_inputs
    companions=partial_form_files.frozen_form_companions(
        data,frozen,snapshot,represented,optional_modules,renamed_paths=renamed_paths)
    omitted_companions=set(replaced_files)|set(excluded_files)
    for name in omitted_companions:companions.pop(name,None)
    if not include_content:
        resource_plan=resources['plan'] if resources else {}
        new_routes=(*resource_plan.get('new_streams',{}).values(),*resource_plan.get('source_streams',{}).values())
        recompiled_declarations=frozen_declarations.keys()|(parents&target.keys())
        companions.update(partial_resource_files.frozen_resource_companions(
            data,frozen,snapshot,surviving,sources.keys()-omitted_companions,new_routes=new_routes,
            removed_modules=module_removed.values(),recompiled_declarations=recompiled_declarations))
        if resources and resources['renamed_paths']:
            companions.update(partial_resource_files.frozen_moved_resources(data,frozen,snapshot,selected-new_ids,resources))
    companions.update(unchanged_resources or {})
    companions.update((name,(oid,raw)) for name,(oid,raw) in frozen_parents.items() if oid in represented)
    inherited={name for name,(oid,_) in companions.items() if oid in moved_inputs and name not in snapshot}
    frozen_inputs={**{name:(oid,raw) for oid,(name,raw,_) in frozen_declarations.items()},
        **form_files,**resource_inputs,**predefined_inputs,**companions}
    for name,raw in unchanged_declarations.items():
        if name in sources and name not in frozen_inputs and definitions[name] in surviving:
            frozen_inputs[name]=companions[name]=(definitions[name],raw)
    for name,(oid,raw) in frozen_inputs.items():
        if name not in snapshot and (oid not in scoped_owners or name in scoped_paths):
            expected[name]=raw;file_owners[name]=[oid]
    carried_form_changes={}
    empty_new_form_modules=set()
    carried_help_routes={}
    carried_help_targets={}
    carried_help_files=set()
    carried_help_omissions=set()
    side_stream_lifecycle=dict(new_streams={},removed_streams={})
    for key,route in index_routes.items():
        if key not in data['entries']:
            side_stream_lifecycle['new_streams'][key]=route
            virtual['entries'][key]=dict(owner_id=route['owner_id'],version=None)
        virtual['entries'][key].update(status='supported',reason='',outputs=[route['path']])
    carried_template_routes={};carried_template_files=set();carried_template_omissions=set()
    empty_template_moves={}
    if inherited or carried_exports or opaque_form_declarations or opaque_template_declarations or template_changes:
        from form_attribute_types import project_type_names,renamed_type_aliases
        import resource_limits as limits

        aliases={}
        for oid in sorted(relocated.keys()-opaque_relocations.keys()):
            aliases.update(renamed_type_aliases(prior(oid),target[oid]))
        for name in inherited:
            if name in expected and name.endswith('/Ext/Form.xml'):
                expected[name]=project_type_names(expected[name],aliases)
        editable={}
        new_modules={}
        forms=partial_form_files.opaque_routes(data,opaque_relocations)
        if not include_content and opaque_form_declarations:
            for key,route,destination,bundle,originals,empty in opaque_help.carried_changes(
                    data,frozen,working,snapshot,opaque_form_declarations,renamed_paths,carried_exports):
                carried_help_files.update(bundle)
                if empty and not originals:
                    continue
                owner=route['owner_id']
                carried_help_routes[key]=route
                carried_help_targets[key]=destination['path']
                selected.add(owner)
                expected.update(bundle)
                file_owners.update((name,[owner]) for name in bundle)
                replaced_files=set(replaced_files)|originals
                carried_help_omissions.update(originals-bundle.keys())
                for name in originals:
                    del carried_exports[name]
                if empty:
                    side_stream_lifecycle['removed_streams'][key]=destination
                    virtual['entries'][key]['outputs']=[]
                else:
                    carried_exports.update((name,key) for name in bundle)
                    if not originals:
                        side_stream_lifecycle['new_streams'][key]=destination
                        virtual['entries'][key]=dict(owner_id=owner,status='supported',version=None)
                    virtual['entries'][key]['outputs']=sorted(bundle)
            if carried_help_routes:
                opaque_help.source_owners(data,platform,source,carried_help_routes)
        if not include_content:
            template_changes=[change for change in template_changes
                              if change[1]['owner_id'] not in removed|opaque_relocations.keys()]
            if opaque_template_declarations:
                template_changes.extend((key,route,bundle,set(originals)) for key,route,bundle,originals in
                    opaque_templates.whole_bundles(data,frozen,working,snapshot,opaque_template_declarations,renamed_paths,carried_exports)
                    if not opaque_templates.same_bundle(bundle,originals))
            for key,route,bundle,originals in template_changes:
                owner=route['owner_id']
                original_path=route['path']
                created=key not in data['entries']
                path=next(iter(bundle)) if created else renamed_paths.get(original_path,original_path)
                if created and path in sources and sources[path][1]['owner_ids']!=[owner]:
                    raise ValueError('New template resource conflicts with an existing file: '+path)
                if created and path!=original_path and original_path in data['files']:
                    if original_path in snapshot and snapshot[original_path]['sha256']!=data['files'][original_path]['sha256']:
                        raise ValueError('Relocated template has a competing edit: '+original_path)
                    renamed_paths[original_path]=path
                    retired.add(original_path)
                    replaced_files=set(replaced_files)|{original_path}
                carried_template_files.update(bundle)
                expected.update(bundle)
                file_owners.update((name,[owner]) for name in bundle)
                empty=opaque_templates.cleared(route,path,bundle)
                if created and empty:
                    empty_template_moves[key]=dict(route,path=path)
                    continue
                carried_template_routes[key]=route
                carried_template_omissions.update(originals-bundle.keys())
                selected.add(owner)
                replaced_files=set(replaced_files)|originals
                for name in originals:
                    carried_exports.pop(name,None)
                if empty:
                    side_stream_lifecycle['removed_streams'][key]=dict(route,path=path)
                    virtual['entries'][key]['outputs']=[]
                else:
                    carried_exports.update((name,key) for name in bundle)
                    if created:
                        side_stream_lifecycle['new_streams'][key]=dict(route,path=path)
                        virtual['entries'][key]=dict(owner_id=owner,status='supported',version=None)
                    virtual['entries'][key]['outputs']=sorted(bundle)
            if carried_template_routes or empty_template_moves:
                opaque_templates.source_owners(data,source,platform,carried_template_routes|empty_template_moves)
        for key,route in forms.items():
            paths=partial_form_files.target_paths(route,renamed_paths)
            if carried_exports.get(paths[route['path']])!=key:
                continue
            for old,name in paths.items():
                if carried_exports.get(name)==key:
                    editable[name]=route
                elif old==route['module'] and old not in data['files'] and name in snapshot and name not in sources:
                    new_modules[name]=(key,route)
        for name in carried_exports:
            if name in carried_help_files or name in carried_template_files:
                continue
            origin,row=sources[name]
            raw=frozen_bytes(frozen,origin,row)
            key=carried_exports[name]
            if branch_edits.get(key)==name:expected[name]=target[key]['raw']
            else:expected[name]=project_type_names(raw,aliases) if name.endswith('/Ext/Form.xml') else raw
            file_owners[name]=row['owner_ids']
            definition=relocated.get(key,{}).get('after')
            if replacements and definition and definition['kind']=='Subsystem' and definition['path']==name:
                content=branch_content_names(raw)&branch_content_names(expected[name])
                if content:
                    nodes=native.Parser(bodies[key].decode('utf-8-sig')).documents()
                    links=native_object_reader.metadata_reference_counts(nodes)
                    retargets={old:new for old,(new,alias) in replacements.items() if old in links and alias in content}
                    if retargets:
                        branch_content_retargets[key]=retargets
                        branch_edits[key]=name
                        branch_content_edits.add(key)
            if name in snapshot:
                actual=frozen_bytes(working,name,snapshot[name])
                if not xml_compare.file_equal(name,expected[name],actual):
                    route=editable.get(name)
                    if route is None:
                        raise ValueError('Cannot edit resource of renamed child without its metadata declaration: '+name)
                    if origin==route['path']:
                        original_links,target_links=partial_form_files.layout_dependencies(expected[name],actual)
                        if original_links!=target_links:
                            form_types.pop(key,None)
                            form_paths.pop(key,None)
                    else:
                        if len(actual)>limits.get('module_bytes'):
                            raise ValueError('Partial module exceeds module_bytes')
                        for proofs in (form_types,form_paths):
                            if key in proofs:
                                proofs[key]['module_path']=name
                    expected[name]=actual
                    carried_form_changes[key]=route
                    selected.add(route['owner_id'])
        for name,(key,route) in new_modules.items():
            raw=frozen_bytes(working,name,snapshot[name])
            if xml_compare.file_equal(name,raw,b''):
                empty_new_form_modules.add(name)
                continue
            if len(raw)>limits.get('module_bytes'):
                raise ValueError('Partial module exceeds module_bytes')
            expected[name]=raw
            file_owners[name]=[route['owner_id']]
            carried_exports[name]=key
            carried_form_changes[key]=route
            selected.add(route['owner_id'])
            virtual['entries'][key]['outputs'].append(name)
            for proofs in (form_types,form_paths):
                if key in proofs:
                    proofs[key]['module_path']=name
    opaque_root=compound is not None and root in selected and data['objects'][root]['definition'] is None
    root_snapshot=snapshot
    root_companions={}
    if opaque_root:
        root_companions={path:data['files'][path] for path,(oid,_) in companions.items()
                         if oid==root and path in data['files'] and path not in snapshot}
        root_snapshot={**root_snapshot,**root_companions}
        inferred_root={key:row['references'] for key,row in resource_links.items() if row['owner_id']==root}
        if inferred_root:
            existing=root_retargets or {}
            root_retargets={**existing,**{key:sorted(set(existing.get(key,()))|pairs.keys()) for key,pairs in inferred_root.items()}}
            root_snapshot={**root_snapshot,**{path:data['files'][path] for path,(oid,_) in resource_inputs.items()
                                        if oid==root and path not in snapshot}}
    root_streams,root_files=partial_resource_files.opaque_root_scope(data,frozen,working,root_snapshot,compound,
        retargeted=root_retargets or ()) if opaque_root else ([],set())
    if opaque_root:
        root_streams=sorted(set(root_streams)|root_added.keys()|root_removed.keys()|root_command_keys)
        root_files.update(command_interface_context[key]['path'] for key in root_command_keys)
    if root_added:
        root_files.update(name for name,row in resources['files'].items() if set(row['streams'])&root_added.keys())
    for name in root_companions.keys()-root_files:
        expected.pop(name);file_owners.pop(name)
    if opaque_root and not (root_edit or root_streams):selected.remove(root)
    for name in snapshot:
        if (name in retired or name in excluded_files or name in carried_exports
                or name in empty_new_form_modules or name in carried_help_files or name in carried_template_files):continue
        if name in sources:owners=set(sources[name][1]['owner_ids'])
        elif name in by_path:owners={by_path[name]['id']}
        elif name in optional_modules:owners={optional_modules[name][0]}
        elif resource_files and name in resource_files:
            owners={resource_files[name]['owner_id']}
            if not owners<=virtual['objects'].keys():raise ValueError('New resource has a deleted owner: '+name)
        else:
            candidates=[oid for prefix,oid in prefixes if name.startswith(prefix)];owners=set(candidates[:1])
            if not owners:
                old=data['files'].get(name)
                if old and removed&set(old['owner_ids']):continue
                raise ValueError('New partial files require explicit creation support: '+name)
        if owners&opaque_relocations.keys():
            raise ValueError('Unverified file change below an unavailable owner: '+name)
        if not owners&selected:continue
        if (owners<=scoped_owners and name not in scoped_paths
                and name in sources and snapshot[name]['sha256']==sources[name][1]['sha256']):continue
        if (owners<=index_owners and name not in index_paths
                and name in sources and snapshot[name]['sha256']==sources[name][1]['sha256']):continue
        if opaque_root and root in owners and name not in root_files:continue
        if len(owners)!=1:raise ValueError('Shared partial structure file ownership: '+name)
        raw=(working/name).read_bytes()
        if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Partial structure files changed while staging')
        expected[name]=raw;file_owners[name]=sorted(owners)
    for name,(source_name,row) in sources.items():
        if ((selected&set(row['owner_ids']))-inferred_owners-scoped_owners-index_owners and not (opaque_root and root in row['owner_ids'])
                and name not in snapshot and name not in companions and name not in replaced_files and name not in carried_exports
                and source_name not in excluded_files and name not in data.get('vendor_support',{})):
            raise ValueError('Materialize every selected owner file before compilation: '+name)
    if root_edit:
        expected[root_registration_edits.PLAN_FILE]=root_edit.raw
        file_owners[root_registration_edits.PLAN_FILE]=[root]
    if root_removed or module_removed:
        expected[partial_resource_files.ROOT_RESOURCE_PLAN]=resource_control
        owners={row['owner_id'] for row in module_removed.values()}
        file_owners[partial_resource_files.ROOT_RESOURCE_PLAN]=sorted(owners|({root} if root_removed else set()))
    projected_interfaces={}
    if not include_content and source is not None and (relocated or inline_command_renames):
        for key,route in frozen_interfaces.items():
            path=renamed_paths.get(route['path'],route['path'])
            if path in expected and path not in snapshot:
                projected=partial_command_interfaces.project_renamed_selectors(
                    data,virtual,source,platform,key,expected[path],expected,relocated,inline_command_renames)
                if projected!=expected[path]:
                    expected[path]=projected
                    projected_interfaces[key]=path
    original_references={}
    if (include_content and read_source is not None) or (not include_content and source is not None):
        import partial_home_page
        import reference_name_projection

        originals={name:expected[name] for name in expected.keys()&snapshot.keys() if reference_name_projection.accepts(name)}
        originals.update(unprojected or {})
        submitted_references=set(originals)
        page=partial_home_page.PATH
        if not include_content and relocated and page in expected and page not in snapshot and page in data['files']:
            originals.setdefault(page,expected[page])
        if include_content:
            projected=reference_name_projection.project_covered(data,virtual,frozen,expected,originals,
                                                               lambda key:read_source({key})[key],platform)
        else:
            projected=reference_name_projection.project_partial(data,virtual,frozen,source,expected,originals,platform)
        original_references={name:originals[name] for name in projected.keys()&submitted_references}
        expected.update(projected)
    proof=dict(schema=1,kind='partial-stored-lifecycle',object_ids=sorted(selected),owner_ids=sorted(parents),
        new_ids=sorted(new_ids),removed_ids=sorted(removed),new_objects=new_rows,
        removed_records=sorted(name for name,row in data['entries'].items() if row['owner_id'] in removed),
        submitted_files={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=file_owners[name]) for name,raw in sorted(expected.items())})
    if predefined_retargets:
        import predefined_rebinding

        proof.update(predefined_rebinding.resource_retarget_plan(predefined_retargets))
    if predefined_bodies:proof['predefined_body_retargets']=predefined_bodies
    if root_streams:proof['opaque_root_streams']=root_streams
    if projected_interfaces:proof['projected_command_interfaces']=projected_interfaces
    if original_references:
        from partial_compilation import projection_proofs

        proof['projected_reference_files']=projection_proofs(original_references)
    if command_interface_context:proof['command_interface_context']=command_interface_context
    if subsystem_content_context:proof['subsystem_content_context']=subsystem_content_context
    if role_rights_context:proof['role_rights_context']=role_rights_context
    if default_assignments:proof['external_default_assignments']=default_assignments
    if exchange_content_routes:proof['opaque_exchange_plan_content']=exchange_content_routes
    if not include_content and (exchange_targets:=partial_exchange_content.prove(
            data,virtual,frozen,expected,source,platform,file_owners=file_owners)):
        proof['exchange_plan_target_context']=exchange_targets
    if index_routes:proof['opaque_index_streams']=index_routes
    if not include_content:
        modules=partial_form_files.edited_opaque_routes(data,frozen,expected,selected-new_ids)
        modules.update((key,route) for key,route in partial_form_files.opaque_routes(data,selected-new_ids).items()
                       if key in form_types or key in form_paths)
        modules.update(carried_form_changes)
        if modules:proof['opaque_form_modules']=modules
        help_routes=opaque_help.edited_routes(data,frozen,expected,selected-new_ids,compound['omitted'],file_owners,
            other_files=carried_exports.keys()|carried_help_files|carried_template_files|
                {name for route in modules.values() for name in (route['path'],route['module'])})
        if resources:
            help_routes.update((key,route) for key,route in new_help.items() if key in resources['plan']['new_streams'])
        help_routes.update(carried_help_routes)
        if help_routes:proof['opaque_help_streams']=help_routes
        if carried_help_targets:proof['carried_help_targets']=carried_help_targets
        if carried_template_routes:proof['opaque_template_streams']=carried_template_routes
        if empty_template_moves:proof['empty_template_moves']=empty_template_moves
    if not include_content:
        affected=removed|relocated.keys()
        if source is not None and (affected or root_command_keys):
            retired_streams=resources['plan']['removed_streams'] if resources else {}
            retained=partial_resource_files.retained_root_resources(data,frozen,expected,source,platform,affected,
                resource_links.keys()|(root_retargets or {}).keys()|retired_streams.keys()|root_removed.keys()|root_command_keys)
            if retained:proof['retained_root_resources']=retained
        name=standalone_exchange.PATH
        if name in expected:
            import cf_records
            additions=resources['plan']['new_streams'] if resources else {}
            routes={**partial_resource_files.root_resource_routes(data),**additions}
            key,=(key for key,route in routes.items() if route['path']==name and route['owner_id']==root)
            old=cf_records.read_records(source,{key})[key] if key in data['entries'] else None
            previous=frozen_bytes(frozen,name,data['files'][name]) if name in data['files'] else None
            removed_streams=resources['plan']['removed_streams'] if resources else {}
            available=(data['entries'].keys()|additions.keys())-removed_streams.keys()
            decoder=native_streams.decoder_context('Configuration',{key},available,required=False)
            retained=None
            if (removed or root_command_keys) and key not in ((root_retargets or {}).keys()|resource_links.keys()):
                retained=standalone_exchange.retain_unaffected(key,expected[name],old,previous,data,
                    removed|relocated.keys(),decoder=decoder)
            proof['standalone_exchange']=retained or standalone_exchange.plan(virtual,key,expected[name],old,previous,
                retain_without_export=not (decoder or removed or key in (root_retargets or {})),source_data=data)
    if root_removed:proof['root_resource_removals']=sorted(root_removed)
    if module_removed:
        proof['module_removals']={row['path']:data['entries'][key]['version'] for key,row in module_removed.items()}
        routes=resources['resources']
        if any(row['owner_id'] in removed or row['owner_id'] in relocated or row['owner_id'] in opaque_relocations
               or key in routes['prior_routes'] and routes['routes'].get(key,{}).get('path')!=row['path']
               for key,row in module_removed.items()):
            proof['retire_resource_control']=True
    if native_module_routes:proof['native_module_removal_routes']=native_module_routes
    if root_retargets:proof['opaque_root_retargets']=root_retargets
    if opaque_removals:proof['opaque_root_removal_ids']=sorted(opaque_removals)
    if carried_collections:proof['carried_collections']=carried_collections
    if opaque_relocations:proof['opaque_relocations']=opaque_relocations
    if carried_exports:proof['carried_exports']=dict(sorted(carried_exports.items()))
    if frozen_branches:proof['frozen_branch_ids']=sorted(frozen_branches)
    if inherited:proof['inherited_relocation_files']=sorted(inherited)
    if branch_edits:proof['branch_edits']=dict(sorted(branch_edits.items()))
    if branch_content_edits:proof['branch_content_edits']=sorted(branch_content_edits)
    if branch_content_retargets:proof['branch_content_retargets']=branch_content_retargets
    if stationary:proof['stationary_content_retargets']={oid:value[2] for oid,value in stationary.items()}
    if stationary_types:proof['stationary_type_retargets']={oid:value[2] for oid,value in stationary_types.items()}
    if form_types:proof['form_type_retargets']=form_types
    if form_paths:proof['form_path_retargets']=form_paths
    if resource_links:proof['resource_reference_retargets']=resource_links
    if native_subsystem_content:proof['native_subsystem_content_retargets']=native_subsystem_content
    if root_renames:proof['root_renames']=root_renames
    if root_edit:
        proof['root_registrations']=root_edit.collections
        roles,language=root_registration_edits.default_reference_plans(data,root_edit,new_rows,target,platform,native_bodies)
        if roles:proof['root_default_roles']=roles
        if language:proof['root_default_language']=language
        if root_edit.properties:proof['root_properties']=root_edit.properties
        carried=root_registration_edits.carried_members(data,root_edit.collections)
        if carried:
            proof['carried_root_members']=carried
            proof['opaque_root_position_ids']=sorted(oid for oid,(before,after) in root_registration_edits.carried_positions(root_edit.collections,carried).items()
                                                   if before!=after)
    if support_lifecycle:
        proof['vendor_support_delta']=support_delta
        virtual['vendor_support']=support['bindings']
    replacement={} if support_lifecycle else partial_vendor_support.submitted_replacement(data,working,proof['submitted_files'])
    if replacement:
        if len(replacement)==1:proof['vendor_support_record']=next(iter(replacement))
        else:proof['vendor_support_records']=sorted(replacement)
    if compound and (compound['bindings'] or compound['omitted']):
        entries={key:copy.deepcopy(virtual['entries'][key]) for key in set(compound['bindings'].values())|set(compound['omitted'].values())}
        for name,key in compound['omitted'].items():entries[key]['outputs'].remove(name)
        for name,key in compound['bindings'].items():entries[key]['outputs'].append(name)
        proof.update(resource_entries=entries,removed_resource_files=sorted(compound['omitted']))
        virtual['entries'].update(copy.deepcopy(entries))
    if resources:
        for key in resources['plan'].get('source_streams',{}).keys()|resources['plan'].get('replacement_streams',{}).keys():
            virtual['entries'][key].update(status='supported',reason='',outputs=sorted(name for name,row in resources['files'].items()
                if key in row.get('target_streams',row['streams'])))
    for key,row in virtual['entries'].items():
        if key in data['entries'] and row['outputs']!=data['entries'][key]['outputs']:
            proof.setdefault('resource_entries',{})[key]=copy.deepcopy(row)
    if relocated:proof['relocated_objects']=relocated
    if relocated or renamed_paths:proof['renamed_paths']=renamed_paths
    record_reoccupied_paths(proof,data['files'],reoccupied)
    if resources:
        proof['resource_lifecycle']=resources['plan']
        proof['removed_records']=sorted(set(proof['removed_records'])|resources['plan']['removed_streams'].keys())
        proof['removed_resource_files']=sorted(set(proof.get('removed_resource_files',()))|resources['replaced']-expected.keys())
        if 'resource_entries' in proof:
            proof['resource_entries']={key:row for key,row in proof['resource_entries'].items() if key not in resources['plan']['removed_streams']}
    if any(side_stream_lifecycle.values()):
        lifecycle=proof.setdefault('resource_lifecycle',dict(new_streams={},removed_streams={}))
        for action,routes in side_stream_lifecycle.items():
            if lifecycle[action].keys()&routes.keys():
                raise ValueError('Opaque resource has conflicting lifecycle paths')
            lifecycle[action].update(routes)
        side_removed=side_stream_lifecycle['removed_streams']
        proof['removed_records']=sorted(set(proof['removed_records'])|side_removed.keys())
        if 'resource_entries' in proof:
            proof['resource_entries']={key:row for key,row in proof['resource_entries'].items() if key not in side_removed}
    if carried_help_omissions or carried_template_omissions:
        proof['removed_resource_files']=sorted(set(proof.get('removed_resource_files',()))
            |carried_help_omissions|carried_template_omissions)
    if support_lifecycle:
        lifecycle=proof.setdefault('resource_lifecycle',dict(new_streams={},removed_streams={}))
        for key,path in support_delta['added'].items():
            lifecycle['new_streams'][key]=dict(owner_id=root,path=path,kind='Configuration',codec='VendorSupport')
        for key,path in support_delta['removed'].items():
            lifecycle['removed_streams'][key]=dict(owner_id=root,path=path,kind='Configuration',codec='VendorSupport',reason='retired-feature')
        proof['removed_records']=sorted(set(proof['removed_records'])|support_delta['removed'].keys())
        proof['removed_resource_files']=sorted(set(proof.get('removed_resource_files',()))|set(support_delta['removed'].values())-expected.keys())
    result=dict(plan=proof,data=virtual,files=expected,records=target)
    if original_references:result['unprojected_files']=original_references
    if supplied_function_members:result['supplied_function_members']=supplied_function_members
    return result
