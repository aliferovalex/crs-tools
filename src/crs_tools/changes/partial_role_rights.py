"""Use native target identities as source context for ibcmd-rs Rights.xml."""
from crs_tools.metadata.native_object_profiles import generated_layout
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.storage.frozen_inputs import frozen_bytes
from collections import defaultdict
from contextlib import nullcontext
from xml.etree import ElementTree as ET
from xml.parsers import expat

from crs_tools.metadata import native_identity
from crs_tools.formats.xml_qnames import MD
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import native_owner_paths
from crs_tools.changes import native_references
from crs_tools.metadata import native_streams
from crs_tools.changes import role_rights_members
from crs_tools.changes import role_rights_native
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references

RIGHTS_TAG='{'+xml_metadata_references.ROLES+'}'
RIGHTS_SUFFIX='/Ext/Rights.xml'
RIGHTS_STREAM,=(suffix for suffix,row in native_streams.routes('Role').items() if row['codec']=='Rights')

# Compiler context only. The resulting target bodies are never installed.
CONTEXT_PROPERTIES={'Subsystem':{},'CommonForm':{'FormType':'Managed'}}
CONTEXT_KINDS=role_rights_members.OWNER_KINDS|CONTEXT_PROPERTIES.keys()
REGISTER_CONTEXT={
    'AccountingRegister':('ChartOfAccounts','ExtDimensionTypes'),
    'CalculationRegister':('ChartOfCalculationTypes',),
}


# Only direct object rights with a verified explicit allow/deny representation.
# UUIDs follow the platform vocabulary in ibcmd-1c-vocab (role_rights).
NATIVE_EDIT = 'native-role-state'
_DIRECT_RIGHTS = {
    'View': 'aa6448f2-be0f-42ea-ba26-1af7f52b5b65',
    'ExternalConnection': '02119c69-f08a-4142-9426-3725d74b7719',
    'UpdateDataBaseConfiguration': '4d87a22d-ca7f-40ba-a367-a4eae62f4a7f',
}


def _check_defaults(tree):
    flags = ('setForNewObjects', 'setForAttributesByDefault', 'independentRightsOfChildObjects')
    if (tree.tag != RIGHTS_TAG+'Rights' or [x.tag for x in tree[:3]] != [RIGHTS_TAG+f for f in flags]
            or [x.text for x in tree[:3]] != ['false', 'true', 'false']):
        raise ValueError('Unsupported native role defaults')


def _grants(root):
    result = {}
    for obj in root.findall(RIGHTS_TAG+'object'):
        name = obj.findtext(RIGHTS_TAG+'name')
        if not name or name in result:
            raise ValueError('Ambiguous native role selector')
        result[name] = {}
        for right in obj.findall(RIGHTS_TAG+'right'):
            key = right.findtext(RIGHTS_TAG+'name')
            if not key or key in result[name]:
                raise ValueError('Ambiguous native role right')
            result[name][key] = (obj, right)
    return result


def direct_targets(data, raw, changed):
    """Only direct grants on known, stable declarations have a simple XML count."""
    try:
        counts = role_rights_native.direct_grants(raw)
    except (ValueError, IndexError, TypeError):
        return None
    if not counts or changed.intersection(counts):
        return None
    targets = {}
    for oid, count in counts.items():
        row = data['objects'].get(oid)
        if not row or not row['definition'] or oid != data['root_id'] and row['parent_id'] != data['root_id']:
            return None
        definition = row['definition']
        name = definition['kind'] + '.' + definition['name']
        if name in targets:
            return None
        targets[name] = count
    return targets


def verify_direct_export(path, raw, expected):
    xml_compare.file_document(path, raw)
    tree = ET.fromstring(raw)
    _check_defaults(tree)
    grants = _grants(tree)
    if ({name: len(items) for name, items in grants.items()} != expected
            or len(tree) != len(expected) + 3
            or any([child.tag for child in right] != [RIGHTS_TAG+'name', RIGHTS_TAG+'value']
                   or right[1].text != 'true' for items in grants.values() for _, right in items.values())):
        raise ValueError('Incomplete direct role export: ' + path)


def _revoke(path, tree, target):
    """Prove that exactly one simple grant was removed from Designer XML."""
    xml_compare.file_document(path, target)
    updated = ET.fromstring(target)
    _check_defaults(tree)
    old, new = _grants(tree), _grants(updated)
    removed = [(name, key) for name, rights in old.items() for key in rights if key not in new.get(name, {})]
    if len(removed) != 1:
        raise ValueError('Hidden native rights require one verified grant removal')
    name, key = removed[0]
    obj, right = old[name][key]
    if (key not in _DIRECT_RIGHTS or len(name.split('.')) != 2 or right.attrib
            or [x.tag for x in right] != [RIGHTS_TAG+'name', RIGHTS_TAG+'value']
            or any(x.attrib or len(x) for x in right) or right[1].text != 'true'):
        raise ValueError('Unsupported grant with hidden native rights')
    obj.remove(right)
    if len(obj) == 1 and not obj.attrib and obj[0].tag == RIGHTS_TAG+'name':
        tree.remove(obj)
    ET.indent(tree)
    ET.indent(updated)
    if ET.tostring(tree) != ET.tostring(updated):
        raise ValueError('Other XML changed alongside hidden native rights')
    return name, _DIRECT_RIGHTS[key]


def _patch_state(raw, doc, owner, right):
    """Splice one existing +1, preserving all other tokens, whitespace and BOM."""
    if (len(doc) != 7 or native.val(doc[0]) not in ('9', '10') or doc[0].quoted
            or [native.render(x) for x in doc[3:]] != ['4294967295', '1', '0', '4294967295']
            or role_rights_native.count(doc[1][0]) != len(doc[1])-1
            or any(not isinstance(row, list) or len(row) != 2 for row in doc[1][1:])):
        raise ValueError('Unsupported native role layout')
    matches = [row for row in doc[1][1:] if native.render(row[0]) == '{1,'+owner+',0,0}']
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous native role selector')
    values = matches[0][1]
    table = role_rights_native.read(values)
    slots = [idx for idx, (key, _) in enumerate(table.states) if key == right]
    if table.extended or len(slots) != 1:
        raise ValueError('Unsupported or ambiguous native role state')
    token = values[2+2*slots[0]]
    if native.val(token) != '1' or token.quoted or token.start < 0:
        raise ValueError('Native role state differs from frozen XML')
    return native.splice(raw, raw.decode('utf-8-sig'), [(token.start, token.end, '-1')])


def retained_edits(data, frozen, source, arguments):
    """A complete XML round trip cannot prove preservation of omitted native rows."""
    edits = {}
    for key, routes in arguments.items():
        if len(routes) != 1:
            continue
        option, path, target = routes[0]
        if option != 'bootstrap-resource' or not path.endswith(RIGHTS_SUFFIX) or path not in data['files']:
            continue
        owner = data['entries'][key]['owner_id']
        definition = data['objects'][owner]['definition']
        if not definition or definition['kind'] != 'Role' or key != owner+RIGHTS_STREAM:
            continue
        original = frozen_bytes(frozen, path, data['files'][path])
        raw = cf_records.read_records(source, {key})[key]
        docs = native.Parser(raw.decode('utf-8-sig')).documents()
        if len(docs) != 1 or len(docs[0]) != 7:
            raise ValueError('Unexpected role stream layout')
        doc = docs[0]
        tree = ET.fromstring(original)
        if not isinstance(doc[1], list) or not doc[1] or role_rights_native.count(doc[1][0]) != len(doc[1])-1:
            raise ValueError('Invalid native role object count')
        if len(doc[1])-1 <= len(tree.findall(RIGHTS_TAG+'object')):
            continue
        xml_compare.file_document(path, original)
        name, right = _revoke(path, tree, target)
        matches = [oid for oid, row in data['objects'].items() if row['definition']
                   and (oid == data['root_id'] or row['parent_id'] == data['root_id'])
                   and row['definition']['kind']+'.'+row['definition']['name'] == name]
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous native role target: '+name)
        edits[key] = _patch_state(raw, doc, matches[0], right)
    if edits and edits.keys() != arguments.keys():
        raise ValueError('Separate edits of roles containing hidden native rights')
    return edits


def verify_retained(edits, changed, records):
    if edits and (changed != edits.keys() or any(records.get(k) != v for k, v in edits.items())):
        raise ValueError('Compiled native role differs outside the verified state')


def project_selectors(raw, renames, tokens):
    """Change exact object selectors only, keeping all other role bytes intact."""
    # Resolve typed selectors and their original byte ranges in one parse.
    # Retaining a complete ElementTree for a large role costs hundreds of MiB.
    parser = expat.ParserCreate(encoding='UTF-8', namespace_separator='}')
    tag = RIGHTS_TAG[1:]
    seen, edits = set(), []
    depth = 0
    in_object = False
    start = None
    text = []

    def opening(name, attrs):
        nonlocal depth, in_object, start
        depth += 1
        if depth == 1 and name != tag+'Rights':
            raise ValueError('Expected role rights')
        if depth == 2:
            in_object = name == tag+'object'
        if depth > 3 and start is not None:
            raise ValueError('Unexpected markup inside a typed metadata reference')
        if depth == 3 and in_object and name == tag+'name':
            start = parser.CurrentByteIndex
            parser.CharacterDataHandler = text.append

    def closing(name):
        nonlocal depth, start
        if depth == 3 and start is not None:
            parser.CharacterDataHandler = None
            value = ''.join(text)
            text.clear()
            target = renames.get(value, value)
            if target in seen:
                raise ValueError('Ambiguous role selector')
            seen.add(target)
            if target != value:
                pos = xml_compare.XML_START_TAG.match(raw, start).end()
                end = parser.CurrentByteIndex
                if b'<' in raw[pos:end] or not all(part.isidentifier() for part in target.split('.')):
                    raise ValueError('Unexpected markup inside a typed metadata reference')
                edits.append((pos, end, target.encode()))
            start = None
        depth -= 1

    def unsupported(*args):
        raise ValueError('Unsupported role XML')

    parser.StartDoctypeDeclHandler = unsupported
    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as exc:
        raise ValueError('Invalid role XML') from exc
    finally:
        # Break Expat's handler cycle so the large input is freed immediately.
        parser.StartElementHandler = parser.EndElementHandler = parser.CharacterDataHandler = None
    if not edits or sum(raw.count(token.encode()) for token in tokens) != len(edits):
        raise ValueError('Unverified occurrence of renamed member in rights')
    return xml_metadata_references.apply_edits(raw, edits)


def target_names(path,raw):
    xml_compare.file_document(path,raw)
    tree=ET.fromstring(raw)
    names=set()
    for node in tree.findall(RIGHTS_TAG+'object'):
        name=(node.findtext(RIGHTS_TAG+'name') or '').strip()
        parts=name.split('.')
        names.add('.'.join(parts[:2]) if len(parts)>=4 and parts[2] in ('StandardAttribute','StandardTabularSection') else name)
        if fields:=role_rights_members.restriction_fields(name):
            for field in node.findall('/'.join(RIGHTS_TAG+part for part in ('right','restrictionByCondition','field'))):
                if field.text:names.update(name+'.'+kind+'.'+field.text.strip() for kind in fields)
    return names


def registered_targets(data,read,platform,names):
    members={name:path for name in names if (path:=role_rights_members.owner_path(name))}
    registered=native_owner_paths.registered_names(data,read,platform,names|{owner for owner,_ in members.values()},
                                                   label='Role rights')
    result={name:row for name,row in registered.items() if name in names and row['kind'] in CONTEXT_KINDS}
    owners={}
    for name,(owner,path) in sorted(members.items()):
        row=registered.get(owner)
        if row is None:continue
        oid=row['owner_id']
        if oid not in owners:owners[oid]=role_rights_members.read_members(read(oid)[1],row)
        chain=role_rights_members.member_chain(owners[oid],path)
        if chain:result[name]=dict(row,members=chain,reference_id=chain[-1]['id'])
    return result


def opaque_routes(data,paths,source,platform):
    """Find a whole existing Rights.xml whose Role body has no XML declaration."""
    return native_owner_paths.retained_resource_routes(data,paths,source,platform,kind='Role',codec='Rights')


def routes(data,frozen,working,snapshot,source,platform,targets,*,unprojected=None):
    paths={path for path in snapshot if path.endswith(RIGHTS_SUFFIX)}
    changed_roles={oid for oid,row in targets.items() if row['kind']=='Role'}
    paths.update(row['path'][:-4]+RIGHTS_SUFFIX for oid,row in targets.items()
                 if oid in changed_roles and row['path'][:-4]+RIGHTS_SUFFIX in data['files'])
    if source is None or not paths or all(row['definition'] is not None for row in data['objects'].values()):return {}
    candidates={}
    defined={row['definition']['path']:oid for oid,row in data['objects'].items() if row['definition']
             and row['definition']['kind']=='Role'}
    defined.update((row['path'],oid) for oid,row in targets.items() if row['kind']=='Role')
    opaque={row['path']:(key,row) for key,row in opaque_routes(data,paths,source,platform).items()}
    for path in sorted(paths):
        declaration=path[:-len(RIGHTS_SUFFIX)]+'.xml';owner=defined.get(declaration)
        if owner is None:
            if path not in opaque:continue
            key,route=opaque[path];owner=route['owner_id']
        else:
            key=owner+RIGHTS_STREAM;route=dict(path=path,owner_id=owner)
        old=data['files'].get(path)
        if old is not None:
            entry=data['entries'].get(key)
            if not entry or entry['owner_id']!=owner or entry['outputs']!=[path] or old['owner_ids']!=[owner]:
                raise ValueError('Role rights source ownership differs: '+path)
            if owner not in changed_roles and snapshot[path]['sha256']==old['sha256']:continue
        prior=frozen_bytes(frozen,path,old) if old is not None else None
        raw=(unprojected or {}).get(path)
        if raw is None:raw=frozen_bytes(working,path,snapshot[path]) if path in snapshot else prior
        if owner not in changed_roles and prior is not None and xml_compare.file_equal(path,prior,raw):continue
        candidates[key]=(route,prior,raw)
    return prove_routes(data,source,platform,candidates)


def prove_routes(data,source,platform,candidates):
    """Bind hidden targets in submitted or inferred Rights.xml files."""
    if not candidates:return {}
    parsed={}
    names=set()
    for key,(route,old,new) in candidates.items():
        path=route['path']
        before=target_names(path,old) if old is not None else set()
        after=target_names(path,new)
        names.update(before|after)
        parsed[key]=(route,before,after)
    result={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        registered=registered_targets(data,read,platform,names)
        for key,(route,old,new) in parsed.items():
            before={name:registered[name] for name in old&registered.keys()}
            after={name:registered[name] for name in new&registered.keys()}
            if before:verify_stream(read(key)[1],before)
            if before or after or route.get('opaque'):result[key]=dict(route,before=before,after=after)
    return result


def verify_stream(raw,proof):
    if {row.get('reference_id',row['owner_id']) for row in proof.values()}-role_rights_native.file_references(raw):
        raise ValueError('Native role rights omitted a verified target')


def register_context(data,read,platform,targets):
    """Resolve the required metadata plans for the rights compiler."""
    scope={};properties=defaultdict(dict)
    for register,row in targets.items():
        oid=register
        kind=row['kind']
        for prop in REGISTER_CONTEXT.get(kind,()):
            docs=native.Parser(read(oid)[1].decode('utf-8-sig')).documents()
            if len(docs)!=1:raise ValueError('Invalid native role rights context: '+oid)
            layout=generated_layout(docs[0],native_object_profiles.layout(kind,platform))
            rule=layout['reference_values'][prop]
            dependency=native_identity.identifier(native.val(native_at(docs[0],rule['path'])))
            registration=data['objects'].get(dependency)
            if registration is None or registration['class_id']!=metadata_identifiers.class_id(rule['target']):
                raise ValueError('Missing native role rights dependency for '+kind+'.'+prop)
            profile=metadata_structure.profile(rule['target'])
            definition=registration['definition']
            dependency_kind=profile['xml_name']
            dependency_docs=native.Parser(read(dependency)[1].decode('utf-8-sig')).documents()
            name=native.val(native_identity.common_identity(dependency_docs,dependency)[2])
            path=metadata_structure.folder(dependency_kind)+'/'+name+'.xml'
            chain=native_owner_paths.owner_chain(data,dependency)
            actual=list(native_owner_paths.declarations(data,read,platform,[chain],{path},label='Role rights'))
            if actual!=[(dependency,dependency_kind,name,path)]:
                raise ValueError('Unverified native role rights dependency for '+kind+'.'+prop)
            properties[oid][prop]=dependency_kind+'.'+name
            if definition is None:
                scope[dependency]=dict(owner_id=dependency,kind=dependency_kind,name=name,path=path)
            oid=dependency
            kind=profile['runtime_name']
    return scope,properties


def compiler_owner_context(data,inputs,source,platform,plans,*,extra_targets=(),read_record=None):
    """Make temporary compiler declarations for verified native owners and fields."""
    from crs_tools.runtime.platform_profiles import version_parts

    targets=[row for plan in plans.values() for row in plan['after'].values()]
    targets.extend(extra_targets)
    scope={row['owner_id']:row for row in targets}
    if not scope:return data,inputs,set()
    files=dict(inputs);objects=dict(data['objects']);q=MD
    version='2.20' if version_parts(platform)[:2]<=(8,3) else '2.21'
    children=defaultdict(set)
    members=defaultdict(dict)
    for row in targets:
        if row.get('members'):
            chain=row['members']
            members[row['owner_id']][tuple((item['kind'],item['name']) for item in chain)]=chain
    for oid,row in objects.items():
        if row['parent_id'] in scope:
            found=scope.get(oid) or row['definition']
            if found:children[row['parent_id']].add((found['kind'],found['name']))
    reader=cf_records.open_cf_records(source,file_backed=True) if read_record is None else nullcontext(read_record)
    with reader as read:
        dependencies,overrides=register_context(data,read,platform,scope)
        scope.update(dependencies)
        for oid,row in scope.items():
            kind=row['kind'];name=row['name'];path=row['path']
            definition=dict(kind=kind,name=name,path=path)
            if objects[oid]['definition']==definition and path in files and path not in data['files']:continue
            if objects[oid]['definition'] or path in files or path in data['files']:
                raise ValueError('Role rights context overlaps a source declaration: '+path)
            tree=ET.Element(q+'MetaDataObject',version=version)
            node=ET.SubElement(tree,q+kind,uuid=oid)
            if kind not in CONTEXT_PROPERTIES:
                runtime=metadata_structure.profile(kind)['runtime_name']
                layout=native_object_profiles.layout(runtime,platform)
                properties=layout['defaults']|overrides.get(oid,{})
                native_owner_paths.write_generated_types(node,runtime,name,oid,read(oid)[1],layout)
            else:
                properties=CONTEXT_PROPERTIES[kind]
            props=ET.SubElement(node,q+'Properties')
            ET.SubElement(props,q+'Name').text=name
            for prop,value in properties.items():ET.SubElement(props,q+prop).text=value
            if kind=='ChartOfCharacteristicTypes':
                types=ET.SubElement(props,q+'Type',{'xmlns:xs':'http://www.w3.org/2001/XMLSchema'})
                ET.SubElement(types,'{http://v8.1c.ru/8.1/data/core}Type').text='xs:string'
            if kind=='Subsystem':
                nested=ET.SubElement(node,q+'ChildObjects')
                for child,name in sorted(children[oid]):ET.SubElement(nested,q+child).text=name
            if oid in members:
                role_rights_members.write_members(node,kind,name,[chain for _,chain in sorted(members[oid].items())],layout)
            files[path]=ET.tostring(tree,encoding='utf-8',xml_declaration=True)
            objects[oid]=dict(objects[oid],definition=definition)
    return dict(data,objects=objects),files,set(scope)


def verify_bindings(data,target_data,source,target,platform,plans,objects,projected):
    result=[]
    for coverage,cf,context,side in ((data,source,objects,'before'),(target_data,target,projected,'after')):
        bound={};checked=set();owners={}
        with cf_records.open_cf_records(cf,file_backed=True) as read:
            for key,plan in plans.items():
                proof=plan[side]
                if proof:verify_stream(read(key)[1],proof)
                for name,row in proof.items():
                    oid=row['owner_id']
                    metadata=context[oid][0]
                    if oid not in checked:
                        chain=native_owner_paths.owner_chain(coverage,oid);path=row['path']
                        actual=list(native_owner_paths.declarations(coverage,read,platform,[chain],{path},label='Role rights'))
                        registration=coverage['objects'][oid]
                        if (actual!=[(oid,row['kind'],row['name'],path)]
                                or tuple(native.val(metadata[slot]) for slot in (2,3,9))!=
                                (registration['class_id'],registration['parent_id'],row['name'])):
                            raise ValueError('Role rights target differs from the native graph: '+name)
                        checked.add(oid)
                    reference=row.get('reference_id',oid)
                    if members:=row.get('members'):
                        if oid not in owners:owners[oid]=role_rights_members.read_members(read(oid)[1],row)
                        _,path=role_rights_members.owner_path(name)
                        if (role_rights_members.member_chain(owners[oid],path)!=members
                                or not {member['id'] for member in members}<=native_references.feature_ids(metadata)):
                            raise ValueError('Role rights member differs from the native graph: '+name)
                    if bound.setdefault(reference,oid)!=oid:
                        raise ValueError('Ambiguous native role rights target: '+name)
        result.append(bound)
    return result
