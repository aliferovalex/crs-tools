"""Refresh verified metadata selectors in existing command interfaces."""
from collections import Counter

import native_resource_references
import native_streams
import object_resources
import xml_compare
import xml_metadata_references
import xml_namespaces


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


def selector(names, slot, value):
    """Return the renamed part and its native slot requirements."""
    if slot != 'Command':
        return (value, '', set()) if value in names.renamed and value.partition('.')[0] == slot else None
    owner, separator, action = value.partition('.StandardCommand.')
    if separator:
        from partial_command_interfaces import standard_selector_codes

        if owner in names.renamed and (codes := standard_selector_codes(owner.partition('.')[0], action)):
            return owner, separator+action, codes
        return None
    if value in names.renamed and (value.startswith('CommonCommand.') or names.old[value][2][:1] == ('Command',)):
        return value, '', {0}
    return None


def project_file(names, old_raw, new_raw, old_path, path, read):
    managed=old_path.endswith('/Ext/Form.xml')
    if managed and b'CommandInterface' not in old_raw and b'CommandName' not in old_raw:
        return old_raw,new_raw
    original = interface_xml(old_raw, old_path, managed)
    candidates = {(panel,slot,value): binding for panel,slot,_,_,value in original[3]
                  if (binding := selector(names, slot, value))}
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
        from form_layout_properties import button_command_slots

        try:
            buttons=button_command_slots(raw)
        except (ValueError,UnicodeError):
            pass
    return panels,buttons


def project_complete(names, before, bindings, source, target, baseline_files, target_files):
    originals = object_resources.routes(source, codecs=CODECS)
    comparison, updates = {}, {}
    for key, route in object_resources.routes(target, codecs=CODECS).items():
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
    from partial_compilation import frozen_file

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
        old = frozen_file(frozen, old_path, file).read_bytes()
        new = originals[path]
        _, effective = project_file(names, old, new, old_path, path, lambda: read(key))
        if effective != new:
            updates[path] = effective
    return updates
