"""Check historical characteristic items against native rows, independently of ibcmd output."""
from crs_tools.changes import metadata_targets, native_references, predefined_rebinding
from crs_tools.changes import metadata_type_references as types
from crs_tools.exports import historical_types, partial_baseline
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.formats.xml_qnames import XR, XSI, qname
from crs_tools.metadata import compiled_graph, native_object_profiles, native_predefined_reader
from crs_tools.storage.frozen_inputs import frozen_bytes

KIND = 'ChartOfCharacteristicTypes'
Q = predefined_rebinding.Q
CORE = '{'+xml_namespaces.CORE+'}'


def eligible(record, key):
    return record['kind'] == KIND and key == record['id']+'.7'


def _alias(index, source, view, oid, declaration, value):
    kind, name, _ = declaration
    obj = view.state['objects'][oid]
    if obj['parent_id'] != view.state['root_id'] or index['entries'][oid]['owner_id'] != oid:
        raise ValueError('Foreign characteristic type owner')
    record = historical_types.pinned_declaration(index, source, view, oid, declaration)
    node = record['node']
    aliases = compiled_graph.generated_type_aliases(record)
    if list(aliases.values()).count(value) != 1:
        raise ValueError('Unverified characteristic TypeId')
    alias, = [k for k,v in aliases.items() if v == value]
    runtime, full, category, *section = types.reference_definition(alias)
    if section or category != 'Ref':
        raise historical_types.Unavailable('Unsupported characteristic type category')
    if native_object_profiles.xml_kind(runtime) != kind:
        raise ValueError('Foreign characteristic type class')
    generated, = [n for n in node.iter(XR+'GeneratedType') if n.get('name') == alias[4:]]
    if full.rsplit('.',1)[-1] != name or generated.get('category') != category:
        raise ValueError('Foreign characteristic type name or category')
    target = metadata_targets.Target(oid,obj['class_id'],obj['parent_id'],native.ZERO,name)
    body = native_references.generated_body(historical_types.body_bytes(view, oid))
    layout = native_object_profiles.layout(runtime, view.state['platform'])
    # Only the ten owner slots and common identity are known for this older header.
    if runtime == 'ExchangePlan' and len(body) == 8 and len(body[1]) == 50 and native.val(body[1][0]) == '36':
        shape = dict(layout['generated_shape'], header_marker='36', header_length=50)
        layout = dict(layout, generated_shape=shape)
    ids = native_references.owner_ids(body,target,layout)
    if native_references.owner_type_id(layout,ids,set(compiled_graph.features(record)),category) != value:
        raise ValueError('Characteristic TypeId differs from native registration')
    return types.CONFIG_NAMESPACE, alias[4:]


def _pattern(pattern, aliases):
    names, qualifiers = [], {}
    for arm in pattern[1:]:
        value = types.native_alternative_key(arm)
        if not value:
            raise ValueError('Invalid native characteristic type')
        code = native.val(arm[0])
        if code == '#':
            names.append(aliases[value])
            continue
        names.append(types.PRIMITIVE_ORDER[code][2][0])
        args = tuple(native.render(a) for a in arm[1:])
        if code == 'B':
            continue
        if code == 'N' and len(args)==3 and args[2] in ('0','1'):
            digits, fraction = (native_predefined_reader.number(v) for v in arm[1:3])
            if not 0 <= fraction <= digits <= 38:
                raise ValueError('Invalid native numeric qualifiers')
            parts = (('Digits',args[0]),('FractionDigits',args[1]),
                     ('AllowedSign','Any' if args[2]=='0' else 'Nonnegative'))
            qualifiers[code] = ('NumberQualifiers',parts)
        elif code == 'S' and len(args)==2 and args[1]=='1':
            native_predefined_reader.number(arm[1])
            qualifiers[code] = ('StringQualifiers',(('Length',args[0]),('AllowedLength','Variable')))
        elif code == 'D' and native.render(arm) in ('{"D"}','{"D","T"}','{"D","D"}'):
            fraction = {():'DateTime',('"T"',):'Time',('"D"',):'Date'}[args]
            qualifiers[code] = ('DateQualifiers',(('DateFractions',fraction),))
        else:
            raise historical_types.Unavailable('Unsupported characteristic qualifiers')
    if len(set(names)) != len(names):
        raise ValueError('Duplicate characteristic type')
    return names, [qualifiers[c] for c in 'NSD' if c in qualifiers]


def verify(raw, rows, aliases, version):
    xml_namespaces.check_declarations(raw, 'Unexpected predefined XML declarations')
    root, scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    if (root.tag != Q+'PredefinedData' or root.attrib !=
            {XSI+'type':'PlanOfCharacteristicKindPredefinedItems','version':version}
            or any((n.tail or '').strip() or (len(n) and (n.text or '').strip())
                   or (n is not root and n.tag != Q+'Item' and n.attrib) for n in root.iter())):
        raise ValueError('Invalid characteristic XML structure')
    it = iter(rows)

    def visit(group, parent):
        if (group.text or '').strip() or (group is not root and not len(group)):
            raise ValueError('Invalid characteristic child group')
        for node in group:
            row = next(it,None)
            if row is None:
                raise ValueError('Extra characteristic item')
            owner, uid, folder, name, code, description, pattern = row
            fields = ('Name','Code','Description','Type','IsFolder')
            if (owner != parent or node.tag != Q+'Item' or node.attrib != {'id':uid}
                    or [n.tag for n in node] != [Q+x for x in fields]+([Q+'ChildItems'] if len(node)==6 else [])
                    or any(len(node[i]) for i in (0,1,2,4))
                    or [node[i].text or '' for i in (0,1,2,4)] != [name,code,description,str(folder).lower()]):
                raise ValueError('Characteristic hierarchy or properties differ')
            names, qualifiers = _pattern(pattern,aliases)
            t = node[3]
            if ((t.text or '').strip() or len(t) != len(names)+len(qualifiers)
                    or any(n.tag != CORE+'Type' or len(n) or qname(n.text or '',scopes[n]) != expected
                           for n,expected in zip(t,names))):
                raise ValueError('Characteristic type differs')
            for n,(tag,values) in zip(t[len(names):],qualifiers):
                if (n.tag != CORE+tag or any(len(v) for v in n)
                        or [(v.tag,v.text) for v in n] != [(CORE+k,v) for k,v in values]):
                    raise ValueError('Characteristic qualifiers differ')
            if len(node)==6:
                visit(node[5],uid)

    visit(root,native.ZERO)
    if next(it,None) is not None:
        raise ValueError('Missing characteristic item')


def context(index, source, left, right, record, key, path):
    if index is None or not eligible(record,key):
        raise historical_types.Unavailable('Missing historical characteristic context')
    historical_types.require_binding(index,source,left,right)
    oid = record['id']
    old, new = left.state, right.state
    for other, token in old['objects'][oid]['externals'].items():
        if other != key:
            if token != new['objects'][oid]['externals'][other]:
                raise historical_types.Unavailable('Multiple changed characteristic streams')
            if old['entries'][other] != new['entries'][other]:
                raise ValueError('Changed characteristic companion under stable version')
    before, after = [native_predefined_reader.characteristic_items(historical_types.body_bytes(v,key))
                     for v in (left,right)]
    # Removing a value or changing its name can change XML references in other owners.
    names = {row[1]:row[3] for row in after}
    if any(names.get(row[1]) != row[3] for row in before):
        raise historical_types.Unavailable('Unverified dependent characteristic references')
    wanted = types.type_ids([r[-1] for rows in (before,after) for r in rows])
    owners = index['type_owners']
    if wanted.intersection(old['objects']) or wanted.intersection(new['objects']):
        raise ValueError('Object UUID used as characteristic TypeId')
    if any(not owners.get(t) for t in wanted):
        raise historical_types.Unavailable('Incomplete characteristic type coverage')
    body = historical_types.body_bytes(left,oid)
    hints = types.type_ids(native.Parser(body.decode('utf-8-sig')).documents())
    providers = partial_baseline.unique_type_owners(owners,wanted | {t for t in hints if owners.get(t)})
    ids = set(providers.values()) | {oid}
    if any(old['entries'][i] != new['entries'][i] for i in ids):
        raise historical_types.Unavailable('Changed historical characteristic context')
    declarations = historical_types.registered(left,ids)
    if (declarations != historical_types.registered(right,ids)
            or declarations[oid] != (KIND,record['name'],record['path'])):
        raise ValueError('Changed characteristic registrations')
    aliases = {t:_alias(index,source,left,providers[t],declarations[providers[t]],t) for t in wanted}
    if len(set(aliases.values())) != len(aliases):
        raise ValueError('Ambiguous characteristic aliases')
    original = frozen_bytes(source,path,index['files'][path])
    declaration = frozen_bytes(source,record['path'],index['files'][record['path']])
    xml_namespaces.check_declarations(declaration, 'Unexpected characteristic declaration')
    version = xml_namespaces.parse(declaration.decode('utf-8-sig'))[0].get('version')
    if not version:
        raise ValueError('Missing characteristic XML version')
    verify(original,before,aliases,version)
    return ids, lambda raw: verify(raw,after,aliases,version)
