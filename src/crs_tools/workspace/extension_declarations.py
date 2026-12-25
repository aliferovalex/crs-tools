"""Checked transformations of borrowed declarations in a Designer extension tree."""
import json
from typing import NamedTuple
from xml.etree import ElementTree as ET

from crs_tools.changes import extension_property_states as states, xml_compare, xml_metadata_references as edits
from crs_tools.formats import native_metadata as n
from crs_tools.formats.xml_qnames import MD, XR, XSI
from crs_tools.metadata import native_features, native_identity, native_object_profiles as profiles
from crs_tools.metadata import metadata_structure, native_object_reader
from crs_tools.exports import export_coverage
from crs_tools.workspace.complete_delta import declaration


def definition(name, oid, raw):
    path, kind, label = declaration(name)
    if b'<!DOCTYPE' in raw.upper():
        raise ValueError('Invalid extension declaration')
    node = export_coverage.declaration_node(ET.fromstring(raw), oid, kind, label)
    return dict(id=oid, path=path, node=node, kind=kind, name=label)


def adopted_parent(oid, records, root, added, names, native):
    """Verify the adopted identity and both levels of a new document/form pair."""
    record = records[oid]
    parent = root
    if record['kind'] == 'Form':
        owner_name = names[oid].rsplit('.', 2)[0]
        parents = [k for k in added if names[k] == owner_name and records[k]['kind'] == 'Document']
        if len(parents) != 1:
            raise ValueError('Missing adopted form owner: '+oid)
        parent = parents[0]
    owner = records[parent]
    prefix = '' if parent == root else names[parent]+'.'
    if names[oid] != prefix+record['kind']+'.'+record['name']:
        raise ValueError('Unexpected adopted declaration path: '+oid)
    state = states.native_state(native[oid], oid, record['name'])
    props = record['node'].find(MD+'Properties')
    if (not state or props is None or props.findtext(MD+'ObjectBelonging') != 'Adopted'
            or props.findtext(MD+'ExtendedConfigurationObject') != state[2]):
        raise ValueError('Unverified adopted declaration: '+oid)
    cls = metadata_structure.bound_class_id(dict(record, parent_id=parent), records)
    groups = native_object_reader.stored_collections(body(native[parent]), owner['kind'])
    if oid not in groups.get(cls, ()):
        raise ValueError('Missing native extension registration: '+oid)
    return parent


def body(raw):
    obj, = n.Parser(raw.decode('utf-8-sig')).documents()
    return obj


def ordered(common, flags):
    if not flags or len(flags) != int(n.val(common[6])):
        raise ValueError('Ambiguous native property states')
    return [n.atom(value) for pair in sorted(flags.items()) for value in pair]


def canonical(raw, oid):
    obj = body(raw)
    common = native_identity.common_identity([obj], oid)
    if native_identity.extension_registration_target(common) is None:
        raise ValueError('Unrecognized extension registration')
    if len(common) > 9:
        common[7:-2] = ordered(common, states.registration_flags(common))
    return obj


def equivalent(before, after, oid):
    return n.render(canonical(before, oid)) == n.render(canonical(after, oid))


class Example(NamedTuple):
    shape: str
    name: str
    target: str
    generated: tuple


def example(raw, oid, kind):
    result = states.native_state(raw, oid)
    if result is None:
        return None
    docs, common, target, flags = result
    name = n.val(common[2])
    if len(docs) != 1 or not name.isidentifier():
        return None
    obj = docs[0]
    generated = []
    if kind == 'CommonModule':
        key = states.STATE_IDS['Module']
        if (common is not obj[1][1] or flags.get(key) != '3'
                or any(v != '2' for k,v in flags.items() if k != key)):
            return None
    else:
        layout = profiles.layout(kind)
        slots = layout['generated_slots']
        if (any(v != '2' for v in flags.values()) or n.val(common[4]) or n.render(common[3]) != '{0}'
                or any(len(group) != 2 or n.val(group[1]) != '0' for group in obj[3:])):
            return None
        categories = layout['generated_categories']
        if len(slots) != 2 * len(categories):
            raise ValueError('Incomplete generated type profile')
        seen = set()
        for category, i, j in zip(categories, slots[::2], slots[1::2]):
            pair = [native_identity.identifier(n.val(obj[1][slot])) for slot in (i,j)]
            if pair[0] == pair[1] or seen.intersection(pair):
                raise ValueError('Duplicate generated identity')
            seen.update(pair)
            generated.append((category, *pair))
            for slot in (i,j):
                obj[1][slot] = n.atom('G'+str(slot))
    common[7:-2] = ordered(common, flags)
    common[1][2], common[2], common[-2] = n.atom('ID'), n.atom('Name', True), n.atom('Base')
    return Example(n.render(obj), name, target, tuple(generated))


def transfer(raw, kind, source_id, source, oid, target):
    """Reuse the exact Designer layout, changing only typed identity fields."""
    if source.shape != target.shape or len(source.generated) != len(target.generated):
        raise ValueError('Different native declaration layouts')
    node = definition(kind+'.'+source.name, source_id, raw)['node']
    info = node.find(MD+'InternalInfo')
    props = node.find(MD+'Properties')
    fields = ['ObjectBelonging', 'Name', 'Comment', 'ExtendedConfigurationObject']
    if kind == 'CommonModule':
        fields.extend(['Global', 'ClientManagedApplication', 'Server', 'ExternalConnection',
                       'ClientOrdinaryApplication', 'ServerCall'])
        if (len(node) != 2 or info is None or len(info) != 1 or info[0].tag != XR+'PropertyState'
                or len(info[0]) != 2 or info[0].findtext(XR+'Property') != 'Module'
                or info[0].findtext(XR+'State') != 'Extended'):
            raise ValueError('Unknown module declaration')
    elif (len(node) != 3 or info is None or len(info) != len(source.generated)
          or node.find(MD+'ChildObjects') is None or len(node.find(MD+'ChildObjects'))):
        raise ValueError('Expected empty borrowed declaration')
    if (props is None or [p.tag for p in props] != [MD+field for field in fields]
            or any(len(p) for p in props) or props.findtext(MD+'ObjectBelonging') != 'Adopted'
            or props.findtext(MD+'ExtendedConfigurationObject') != source.target):
        raise ValueError('Unverified borrowed property set')
    tree = ET.fromstring(raw)
    raw = edits.replace_values(raw, tree, {tree[0]:oid}, attribute='uuid')
    if source.generated:
        tree = ET.fromstring(raw)
        rename = {}
        for element, (category, tid, vid) in zip(tree[0].find(MD+'InternalInfo'), source.generated):
            if (element.tag != XR+'GeneratedType' or element.get('category') != category
                    or element.get('name') != profiles.generated_name(kind, category, source.name)
                    or len(element) != 2 or element.findtext(XR+'TypeId') != tid
                    or element.findtext(XR+'ValueId') != vid):
                raise ValueError('Unknown generated type')
            rename[element] = profiles.generated_name(kind, category, target.name)
        raw = edits.replace_values(raw, tree, rename, attribute='name')
    tree = ET.fromstring(raw)
    props = tree[0].find(MD+'Properties')
    values = {props.find(MD+'Name'):target.name, props.find(MD+'ExtendedConfigurationObject'):target.target}
    for element, (_, tid, vid) in zip(tree[0].findall(MD+'InternalInfo/'+XR+'GeneratedType'), target.generated):
        values[element.find(XR+'TypeId')] = tid
        values[element.find(XR+'ValueId')] = vid
    return edits.replace_values(raw, tree, values)


def enum_reference(type_id, rows, names, read, xml):
    # Prefix facts narrow the selection. Only a native Ref slot and its XML can prove it.
    slot = profiles.layout('Enum')['generated_slots'][0]
    oid, = (key for key,row in rows.items() if key == row[2] and names[key].startswith('Enum.')
            and names[key].count('.') == 1
            and type_id in json.loads(row[-1])[2] and n.val(body(read(key))[1][slot]) == type_id)
    path, _, name = declaration(names[oid])
    node = definition(names[oid], oid, xml(path))['node']
    ref, = (el for el in node.findall(MD+'InternalInfo/'+XR+'GeneratedType') if el.findtext(XR+'TypeId') == type_id)
    if ref.get('category') != 'Ref' or ref.get('name') != profiles.generated_name('Enum', 'Ref', name):
        raise ValueError('Unconfirmed enumeration reference')
    return ref.get('name')


def subsystem(raw, before, after, names, added):
    content = after[1][7]
    entry = content.pop()
    oid = n.val(entry[2][1])
    if (len(content) < 3 or n.val(content[1]) != str(len(content)-1)
            or oid not in added or not names[oid].startswith('DataProcessor.')
            or len(entry) != 3 or len(entry[2]) != 2 or n.val(entry[2][0]) != '1'
            or n.render(entry[:2]) != n.render(content[-1][:2])):
        raise ValueError('Unverified subsystem member')
    content[1] = n.atom(len(content)-2)
    if n.render(before) != n.render(after):
        raise ValueError('Additional subsystem changes')
    tree = ET.fromstring(raw)
    items = tree[0].find(MD+'Properties/'+MD+'Content')
    if (items is None or len(items) != len(content)-2 or any(
            x.tag != XR+'Item' or x.get(XSI+'type') != 'xr:MDObjectRef'
            or x.text != names[n.val(y[2][1])] for x,y in zip(items,content[2:]))):
        raise ValueError('Subsystem contents differ from Git')
    end = xml_compare.element_spans(raw, tree, {items[-1]})[items[-1]][1]
    text = f'\r\n\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">{names[oid]}</xr:Item>'
    return raw[:end]+text.encode()+raw[end:]


def document(raw, before, after, resolve):
    """Prove a single appended, borrowed, simple EnumRef attribute."""
    profile = profiles.layout('Document')['inline_collections']['Attribute']
    slot = profile['slot']
    group = after[slot]
    item = group.pop()
    if len(group) < 3 or n.val(group[1]) != str(len(group)-1):
        raise ValueError('Unsupported attribute count')
    group[1] = n.atom(len(group)-2)
    for existing in before[slot][2:]:
        # Earlier revision 5 lacks the two default fields present in revision 6.
        if len(existing[0]) == 5 and n.val(existing[0][0]) == '5':
            existing[0][0] = n.atom(6)
            existing[0].extend([n.atom(0), [n.atom(1), n.atom(n.ZERO)]])
    if n.render(before) != n.render(after):
        raise ValueError('Additional document changes')
    oid = native_identity.identifier(native_features.attribute_id(item))
    common = native_identity.common_identity([item], oid)
    name = n.val(common[2])
    parent = native_identity.extension_registration_target(common)
    flags = states.registration_flags(common)
    pattern = native_features.attribute_pattern(item)
    template = n.Parser(profile['template']).documents()[0]
    if (not name.isidentifier() or parent in (None, n.ZERO, oid) or n.val(common[4])
            or n.render(common[3]) != '{0}' or not flags or len(flags) != 2 or set(flags.values()) != {'2'}
            or len(pattern) != 2 or len(pattern[1]) != 2 or n.val(pattern[1][0]) != '#'):
        raise ValueError('Unsupported borrowed attribute')
    template[0][1][1][1:3] = [common, pattern]
    if n.render(template) != n.render(item):
        raise ValueError('Nondefault attribute layout')
    typename = resolve(native_identity.identifier(n.val(pattern[1][1])))
    tree = ET.fromstring(raw)
    nodes = tree[0].findall(MD+'ChildObjects/'+MD+'Attribute')
    if ([a.get('uuid') for a in nodes] != [native_features.attribute_id(a) for a in group[2:]]
            or any(a.get('uuid') == oid or a.findtext(MD+'Properties/'+MD+'Name','').casefold() == name.casefold()
                   for a in nodes)):
        raise ValueError('Unexpected document attributes')
    for node, entry in zip(nodes, group[2:]):
        previous = native_identity.common_identity([entry], node.get('uuid'))
        properties = node.find(MD+'Properties')
        if (properties is not None and properties.findtext(MD+'ObjectBelonging') == 'Adopted'
                and properties.findtext(MD+'ExtendedConfigurationObject') == native_identity.extension_registration_target(previous)
                and states.registration_flags(previous) == flags
                and [x.tag for x in properties] == [MD+k for k in ('ObjectBelonging','Name','Comment',
                                                                    'ExtendedConfigurationObject','Type')]):
            break
    else:
        raise ValueError('No matching borrowed attribute')
    if b'xmlns:v8="http://v8.1c.ru/8.1/data/core"' not in raw or b'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config"' not in raw:
        raise ValueError('Unknown Designer namespaces')
    fields = ('<ObjectBelonging>Adopted</ObjectBelonging>', f'<Name>{name}</Name>', '<Comment/>',
              f'<ExtendedConfigurationObject>{parent}</ExtendedConfigurationObject>',
              '<Type>', f'\t<v8:Type>cfg:{typename}</v8:Type>', '</Type>')
    lines = [f'<Attribute uuid="{oid}">', '\t<InternalInfo/>', '\t<Properties>',
             *('\t\t'+field for field in fields), '\t</Properties>', '</Attribute>']
    end = xml_compare.element_spans(raw, tree, {nodes[-1]})[nodes[-1]][1]
    insert = ''.join('\r\n\t\t\t'+line for line in lines).encode()
    return raw[:end]+insert+raw[end:], (oid, name)
