"""Refresh verified metadata selectors in existing command interfaces."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from collections import Counter
from typing import NamedTuple

from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.metadata import native_asset_owners
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


CODECS={'CommandInterface','ManagedForm'}


def accepts(path):
    return (path == 'Ext/MainSectionCommandInterface.xml' or path == 'Ext/CommandInterface.xml'
            or path.endswith(('/Ext/CommandInterface.xml','/Ext/Form.xml')))


def interface_xml(raw, path, managed):
    xml_compare.file_document(path, raw)
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    if managed:
        slots=list(xml_metadata_references.form_command_interface_slots(root))
        q='{'+xml_metadata_references.FORM+'}'
        counts=Counter(node.get('id') for node in root.iter(q+'Button'))
        for button,node,value in xml_metadata_references.form_button_commands(root):
            number,name=button.get('id'),button.get('name')
            if number and name and counts[number]==1:
                slots.append((('Button',number,name),'Command',node,'',value))
    else:
        slots=[(None,*slot) for slot in xml_metadata_references.command_interface_slots(root)]
    return text, root, scopes, slots


def slot_key(scope, kind, value):
    """A managed control keeps its identity by ID if its name was edited."""
    return (scope[:2] if isinstance(scope,tuple) else scope),kind,value


def rewrite(raw, xml, renames):
    text, root, scopes, slots = xml
    edits = [(node,attribute,renames[key]) for scope,kind,node,attribute,value in slots
             if (key:=slot_key(scope,kind,value)) in renames]
    if not edits:
        return raw
    for node, attribute, name in edits:
        if attribute:
            node.set(attribute, name)
        else:
            node.text = name
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def selector(available, slot, value):
    """Resolve a verified name and its native action codes for a rename or a replacement."""
    if slot != 'Command':
        return (value, '', set()) if value in available and value.partition('.')[0] == slot else None
    owner, separator, action = value.partition('.StandardCommand.')
    if separator:
        from crs_tools.changes.partial_command_interfaces import standard_selector_codes

        if owner in available and (codes := standard_selector_codes(owner.partition('.')[0], action)):
            return owner, separator+action, codes
        return None
    if value in available and (value.startswith('CommonCommand.') or value.rpartition('.')[0].endswith('.Command')):
        return value, '', {0}
    return None


def project_file(names, old_raw, new_raw, old_path, path, read):
    managed=old_path.endswith('/Ext/Form.xml')
    if managed and b'CommandInterface' not in old_raw and b'CommandName' not in old_raw:
        return old_raw,new_raw
    original = interface_xml(old_raw, old_path, managed)
    candidates = {(panel,slot,value): binding for panel,slot,_,_,value in original[3]
                  if (binding := selector(names.renamed, slot, value))}
    if not candidates:
        return old_raw, new_raw
    native=read()
    panels,buttons=native_slots(native,managed,candidates)
    renames = {}
    for (scope,slot,value), (label,suffix,codes) in candidates.items():
        if isinstance(scope,tuple):
            command=buttons.get(scope[1:])
            ids={command[1]} if command and command[0] in codes else set()
        elif scope in panels:
            links,commands=panels[scope]
            ids={oid for code,oid in commands if code in codes} if slot=='Command' else links[slot]
        else:
            continue
        if changed := names.change(label, ids):
            renames[slot_key(scope,slot,value)] = changed+suffix
    if not renames:
        return old_raw, new_raw
    return rewrite(old_raw, original, renames), rewrite(new_raw, interface_xml(new_raw, path, managed), renames)


def native_slots(raw, managed, candidates):
    if not managed:
        return {None:native_resource_references.command_interface_slots(raw)},{}
    panels,buttons={},{}
    if any(isinstance(scope,str) for scope,_,_ in candidates):
        try:
            panels=native_resource_references.form_command_interface_slots(raw)
        except (ValueError,UnicodeError):
            pass
    if any(isinstance(scope,tuple) for scope,_,_ in candidates):
        from crs_tools.changes.form_layout_properties import button_command_slots

        try:
            buttons=button_command_slots(raw)
        except (ValueError,UnicodeError):
            pass
    return panels,buttons


def bound_form_commands(path, xml, raw, commands):
    """Match typed command fields to XML by panel or unique button identity."""
    return bound_form_slots(path,interface_xml(xml,path,True)[3],raw,commands)


def bound_form_slots(path, slots, raw, commands):
    from crs_tools.changes.form_layout_properties import button_command_slots

    expected={}
    for scope,kind,_,_,value in slots:
        binding=selector(commands,kind,value)
        if binding:
            name,_,codes=binding
            for code in codes or {None}:
                expected[scope,kind,code,commands[name]]=slot_key(scope,kind,value)
    sites=[]
    scopes={entry[0] for entry in expected}
    if any(isinstance(scope,tuple) for scope in scopes):
        atoms={}
        for key,(code,oid) in button_command_slots(raw,command_atoms=atoms).items():
            sites.append((('Button',*key),'Command',code,oid,atoms[key]))
    if any(isinstance(scope,str) for scope in scopes):
        native_resource_references.form_command_interface_slots(raw,selector_atoms=sites)
    missing=set(expected.values())
    for scope,kind,code,oid,atom in sites:
        key=scope,kind,code,oid
        if key in expected:
            missing.discard(expected[key])
            yield expected[key],oid,atom
    if missing:
        raise ValueError('Form selector does not match its native field or action: '+path)


class FormTarget(NamedTuple):
    reference: str
    owner: str


def stored_slots(xml):
    """Return selectors whose identities can be checked in a stored owner."""
    from crs_tools.metadata import native_commands
    from crs_tools.changes.partial_command_interfaces import stored_command

    for scope,slot,_,_,value in xml[3]:
        if slot in ('Role','CommandGroup'):
            kind,_,name=value.partition('.')
            if kind!=slot or not name or '.' in name:continue
            code=None
        elif slot=='Command' and (command:=stored_command(value)):
            kind,name,code=command
        elif slot=='Command' and '.Command.' in value:
            parts=value.split('.')
            if len(parts)!=4 or parts[2]!='Command' or not all(parts) or parts[0] not in native_commands.owner_profiles():
                continue
            kind,name,code=parts[0],parts[1],0
        else:continue
        yield slot_key(scope,slot,value),kind,name,code


def form_targets(xml,owners,read,platform,objects=None):
    """The layout names a feature, while the repository depends on its owner."""
    from crs_tools.metadata import native_commands
    from crs_tools.formats import native_metadata as native

    targets={};commands={}
    for key,kind,name,_ in stored_slots(xml):
        owner=owners.get(kind+'.'+name)
        if not owner:continue
        selector=key[2].partition('.StandardCommand.')[0]
        _,inline,title=selector.partition('.Command.')
        reference=owner
        if inline:
            if owner not in commands:
                body=native.Parser(read(owner).decode('utf-8-sig')).documents()
                metadata=objects[owner][0] if objects is not None else None
                names=native_commands.owner_names(body,owner,name,kind,platform,metadata=metadata)
                commands[owner]={label:oid for oid,label in names.items()}
            reference=commands[owner].get(title)
            if not reference:raise ValueError('Form command differs from its native owner: '+selector)
        targets[selector]=FormTarget(reference,owner)
    return targets


def stage_stored_slots(raw,xml,targets):
    edits={}
    for key,_,_,code in stored_slots(xml):
        target=targets.get(key[2].partition('.StandardCommand.')[0])
        if target:edits[key]=(str(code)+':' if code is not None else '')+target.reference
    return rewrite(raw,xml,edits)


def selector_dependencies(request,path,xml,layout,*,source=False):
    """Resolve external selectors in one snapshot, then prove each typed native slot."""
    from crs_tools.metadata import native_commands
    from crs_tools.changes import native_references

    if 'CommandInterface' not in xml and 'CommandName' not in xml:
        return {}
    slots=interface_xml(xml.encode('utf-8'),path,True)[3]
    if not slots:
        return {}
    index=request['_source_types' if source else '_compiled_types']
    reader=native_references.catalog(request)
    if source:
        reader=reader.original
    names={}
    owners={}
    inline={}
    for scope,_,_,_,value in slots:
        name=value.partition('.StandardCommand.')[0]
        if name in names:
            continue
        prefix,separator,command=name.partition('.Command.')
        kind,_,title=prefix.partition('.')
        owner=reader.select(kind,title,label='Form selector').object_id
        if owner not in index.inventory:
            target=request.get('_native_form_targets',{}).get(name)
            if not target or target.owner!=owner:
                raise ValueError('Form selector differs from its native owner: '+prefix)
            names[name]=target.reference
            owners[target.reference]=owner
            continue
        if index.metadata_path(owner)!=prefix:
            raise ValueError('Form selector differs from its native owner: '+prefix)
        oid=owner
        if separator:
            if owner not in inline:
                verified=native_commands.verified_inline_commands(index,owner)
                inline[owner]={title:key for key,title in verified.items()}
            oid=inline[owner].get(command)
            if not oid or index.owner_for_feature(oid)!=owner:
                raise ValueError('Form command differs from its native owner: '+name)
        names[name]=oid
        owners[oid]=owner
    return {oid:owners[oid] for _,oid,_ in bound_form_slots(path,slots,layout,names)}


def form_command_substitutions(path, xml, raw, names, *, target=None):
    """For an edited layout require the same selector to bind the new command."""
    commands={name:old for old,(_,name) in names.items()}
    if not commands:
        return {},[]
    final=None
    if target is not None:
        new={name:names[old][0] for name,old in commands.items()}
        final={slot for slot,_,_ in bound_form_commands(path,*target,new)}
    pairs,edits={},[]
    for slot,oid,atom in bound_form_commands(path,xml,raw,commands):
        if final is None or slot in final:
            pairs[oid]=names[oid][0]
            edits.append((atom.start,atom.end,pairs[oid]))
    return pairs,edits


def project_complete(names, before, bindings, source, target, baseline_files, target_files):
    originals = native_asset_owners.routes(source, codecs=CODECS)
    comparison, updates = {}, {}
    for key, route in native_asset_owners.routes(target, codecs=CODECS).items():
        prior = originals.get(key)
        if prior is None or prior['owner_id'] != route['owner_id'] or key not in before:
            continue
        old_path, path = prior['path'], route['path']
        if bindings.get(old_path) != key or path not in target_files:
            continue
        old, new = baseline_files[old_path], target_files[path]
        original, effective = project_file(names, old, new, old_path, path, lambda: before[key])
        if original != old:
            comparison[old_path] = original
        if effective != new:
            updates[path] = effective
    return comparison, updates


def covered_path(data, key, stream):
    identity, _, suffix = key.partition('.')
    owner = stream['owner_id']
    entry = data['objects'].get(owner)
    if not entry or key not in entry['entries'] or stream['status'] != 'supported':
        return None
    root = owner == data['root_id']
    definition = {'kind': 'Configuration', 'path': 'Configuration.xml'} if root else entry['definition']
    if definition is None or (not root and identity != owner):
        return None
    route = native_streams.routes(definition['kind']).get('.'+suffix, {})
    codec=route.get('codec')
    if codec not in CODECS:
        return None
    path = native_streams.export_path(definition, route)
    if codec=='ManagedForm':
        return path if path in stream['outputs'] and set(stream['outputs'])<={path,path[:-4]+'/Module.bsl'} else None
    return path if stream['outputs'] == [path] else None


def project_covered(names, data, target, frozen, originals, read):
    candidates = {path for path in originals if accepts(path)}
    if not candidates:
        return {}
    updates = {}
    for key, entry in data['entries'].items():
        current = target['entries'].get(key, {})
        if candidates.isdisjoint(current.get('outputs', ())) or current['owner_id'] != entry['owner_id']:
            continue
        old_path = covered_path(data, key, entry)
        path = covered_path(target, key, current)
        if old_path is None or path not in candidates:
            continue
        file = data['files'].get(old_path)
        if file is None or file['owner_ids'] != [entry['owner_id']]:
            raise ValueError('Unverified command interface ownership: '+old_path)
        old = frozen_bytes(frozen, old_path, file)
        new = originals[path]
        _, effective = project_file(names, old, new, old_path, path, lambda: read(key))
        if effective != new:
            updates[path] = effective
    return updates
