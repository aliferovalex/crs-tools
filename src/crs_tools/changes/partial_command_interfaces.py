"""Supply verified native references to the stock command-interface compiler."""

from crs_tools.storage.frozen_inputs import frozen_bytes
from collections import defaultdict
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

from crs_tools.metadata.native_commands import declared_inline_commands
from crs_tools.metadata import metadata_structure
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.formats.xml_qnames import MD
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


OPTION='bootstrap-command-interface'
MAIN_SECTION_PATH='Ext/MainSectionCommandInterface.xml'
OWNED_KINDS=('Subsystem','CommonCommand')
OWNED_SUFFIX='/Ext/CommandInterface.xml'

# Selector vocabulary of ibcmd-rs interface_assets::standard_command_code.
# The compiler still writes the entire stream and the independent exporter
# checks the readable name (including whether the owner enables the command).
OPEN_LIST_KINDS=frozenset(('AccountingRegister','AccumulationRegister','BusinessProcess','CalculationRegister',
    'Catalog','ChartOfAccounts','ChartOfCalculationTypes','ChartOfCharacteristicTypes','Document',
    'DocumentJournal','Enum','ExchangePlan','InformationRegister','Task'))
STANDARD_CODES={
    **{kind:{'OpenList':0} for kind in OPEN_LIST_KINDS},
    'Constant':{'Open':100},'CommonForm':{'Open':100},'DataProcessor':{'Open':0},'Report':{'Open':0},
}
for _kind in ('BusinessProcess','Catalog','ChartOfAccounts','Document','InformationRegister'):
    STANDARD_CODES[_kind]['Create']=1
STANDARD_CODES['Catalog']['CreateFolder']=2
STANDARD_CODES['ChartOfCharacteristicTypes'].update(CreateFolder=1,Create=2)


def standard_selector_codes(kind, command):
    """Return the known native action codes for a readable standard command."""
    code = STANDARD_CODES.get(kind, {}).get(command)
    if code is None:
        return set()
    return {0, 100} if code in (0, 100) else {code}


def stationary_inline_renames(data, target, prior):
    """Find old command names whose UUID survives under a new name."""

    result = {}
    for oid in target.keys()&data['objects'].keys():
        old,new = prior(oid),target[oid]
        if (old['path'],old['name'])!=(new['path'],new['name']):
            continue
        after = declared_inline_commands(new)
        if not after:
            continue
        names = {name for value,name in declared_inline_commands(old).items()
                 if value in after and after[value]!=name}
        if names:
            label = native_owner_paths.stored_qualified_name(data['objects'],data['root_id'],oid)
            if label:
                result[label]=(oid,names)
    return result


def renamed_inline_selectors(data, target, source, platform, raw, files, selectors, pending):
    with cf_records.open_cf_records(source,file_backed=True) as read:
        bindings = inline_root_commands(
            data,read,platform,raw,{value for code,value in selectors if code==0},set(),{})
    original = {(row['owner_id'],row['name']):value for value,row in bindings.items()}
    declarations = {}
    for node,attribute,owner,label,command in pending:
        if owner not in declarations:
            path = target['objects'][owner]['definition']['path']
            declaration = ET.fromstring(files[path])[0]
            declarations[owner] = declared_inline_commands(dict(node=declaration))
        value = original.get((owner,command))
        name = declarations[owner].get(value)
        if name is None:
            raise ValueError('Main section inline command does not preserve its native UUID: '+label+'.Command.'+command)
        yield node,attribute,label+'.Command.'+name,'Command',value,{0}


def project_renamed_selectors(data, target, source, platform, key, raw, files, relocated, inline_renames):
    """Render new names for typed selectors with unchanged native bindings."""
    from crs_tools.metadata import native_object_profiles

    root_id = data['root_id']
    renamed = {}
    for oid,move in relocated.items():
        kind = move['before']['kind']
        if (kind not in STANDARD_CODES and kind not in native_object_profiles.profiles()
                and kind not in ('Subsystem','Role','CommandGroup','CommonCommand')):
            continue
        old = native_owner_paths.stored_qualified_name(data['objects'],root_id,oid)
        new = native_owner_paths.stored_qualified_name(target['objects'],root_id,oid)
        if old and new and old!=new:
            renamed[old]=(oid,new,kind)
    if not (renamed or inline_renames):
        return raw
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    edits,inline = [],[]
    for slot,node,attribute,value in xml_metadata_references.command_interface_slots(root):
        prefix,separator,command = value.partition('.StandardCommand.')
        if slot=='Command' and not separator:
            prefix,separator,command = value.partition('.Command.')
        move = renamed.get(prefix)
        if move is None:
            if separator=='.Command.' and prefix in inline_renames:
                oid,names = inline_renames[prefix]
                if command in names:
                    inline.append((node,attribute,oid,prefix,command))
            continue
        oid,name,kind = move
        codes = set()
        if slot=='Command':
            if separator=='.Command.':
                inline.append((node,attribute,oid,name,command))
                continue
            if separator:
                codes = standard_selector_codes(kind, command)
                if not codes:
                    continue
            elif kind=='CommonCommand':
                codes = {0}
            else:
                continue
        elif separator or slot!=kind:
            continue
        edits.append((node,attribute,name+separator+command,slot,oid,codes))
    if not (edits or inline):
        return raw
    links,commands = native_resource_references.command_interface_slots(cf_records.read_records(source,{key})[key])
    if inline:
        edits.extend(renamed_inline_selectors(data,target,source,platform,raw,files,commands,inline))
    for node,attribute,name,slot,oid,codes in edits:
        verified = bool({(code,oid) for code in codes}&commands) if codes else oid in links[slot]
        if not verified:
            raise ValueError('Command interface rename differs from the native '+slot+' selector: '+name)
        if attribute:
            node.set(attribute,name)
        else:
            node.text=name
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def stored_command(selector):
    """Resolve the compiler action for a common or standard stored command."""
    parts=selector.split('.')
    if len(parts)==2 and parts[0]=='CommonCommand':
        return (*parts,0)
    if len(parts)==4 and parts[2]=='StandardCommand':
        code=STANDARD_CODES.get(parts[0],{}).get(parts[3])
        if code is not None:
            return parts[0],parts[1],code
    return None


def stored_bindings(data,read,platform,names):
    """Match typed references by exact native class and registered path."""
    wanted=defaultdict(dict);kinds=set()
    for slot,selector in names:
        parts=selector.split('.')
        if slot=='Command':
            command=stored_command(selector)
            if command is None:continue
            kind,name,code=command
            path=metadata_structure.folder(kind)+'/'+name+'.xml'
            proof=dict(slot=slot,codes=[code])
        else:
            names_in_path=parts[1::2]
            if len(parts)%2 or not all(names_in_path) or set(parts[::2])!={slot}:
                continue
            if len(parts)!=2 and slot!='Subsystem':continue
            kind=slot
            path='/'.join(metadata_structure.folder(kind)+'/'+name for name in names_in_path)+'.xml'
            proof=dict(slot=slot)
        kinds.add(kind)
        wanted[path][selector]=proof
    if not wanted:return {}
    classes={metadata_identifiers.class_id(kind) for kind in kinds}
    chains=[native_owner_paths.owner_chain(data,oid) for oid,row in data['objects'].items()
            if row['definition'] is None and row['class_id'] in classes]
    result={}
    for oid,kind,name,path in native_owner_paths.declarations(data,read,platform,chains,wanted.keys(),label='Command interface'):
        for selector,route in wanted[path].items():
            proof=dict(route,owner_id=oid,kind=kind,owner_name=name,reference_id=oid,path=path)
            if result.setdefault(selector,proof)!=proof:raise ValueError('Ambiguous native interface selector: '+selector)
    return result


def bindings(data,read,platform,raw,existing=None):
    text=raw.decode('utf-8-sig')
    xml_compare.document(text)
    tree,_=xml_namespaces.parse(text)
    names={(slot,value) for slot,_,_,value in xml_metadata_references.command_interface_slots(tree)}
    result=stored_bindings(data,read,platform,names)
    inline_ids=None if existing is None else existing[1].keys()-data['objects'].keys()
    for value,row in inline_root_commands(data,read,platform,raw,inline_ids,
            set(),{},hidden_only=True).items():
        selector=f"{row['kind']}.{row['owner_name']}.Command.{row['name']}"
        if ('Command',selector) not in names:continue
        path=metadata_structure.folder(row['kind'])+'/'+row['owner_name']+'.xml'
        proof=dict(row,slot='Command',reference_id=value,codes=[0],path=path)
        if result.setdefault(selector,proof)!=proof:raise ValueError('Ambiguous native command selector: '+selector)
    if existing is not None:
        links,commands=existing
        for selector,row in result.items():
            value=row['reference_id'];slot=row['slot']
            if slot!='Command':
                if value not in links[slot]:raise ValueError('Frozen XML reference differs from its native slot: '+selector)
                continue
            actual=commands.get(value,set())
            if '.StandardCommand.' in selector:
                code,=row['codes']
                actual=actual&({0,100} if code in (0,100) else {code})
            if not actual:raise ValueError('Frozen XML command differs from its native selector: '+selector)
            row['codes']=sorted(actual)
    return result


def owned_routes(data,paths):
    """Find existing canonical interfaces of represented non-root owners."""
    for path in paths & data['files'].keys():
        if not path.endswith(OWNED_SUFFIX):continue
        owners=data['files'][path]['owner_ids']
        if len(owners)!=1:continue
        oid,=owners
        definition=data['objects'][oid]['definition']
        if oid==data['root_id'] or definition is None:continue
        kind=definition['kind']
        directory=PurePosixPath(definition['path']).with_suffix('')
        for suffix,route in native_streams.routes(kind).items():
            if route['codec']!='CommandInterface' or (directory/route['path']).as_posix()!=path:continue
            key=oid+suffix;entry=data['entries'].get(key)
            if entry and entry['owner_id']==oid and entry['status']=='supported' and entry['outputs']==[path]:
                yield key,dict(owner_id=oid,kind=kind,codec=route['codec'],path=path)


def interface_routes(data,paths):
    """Find canonical interfaces with one verified existing native stream."""
    for key,route in native_owner_paths.root_resource_routes(data).items():
        if (route['path']==MAIN_SECTION_PATH and MAIN_SECTION_PATH in paths
                and data['entries'][key]['outputs']==[MAIN_SECTION_PATH]):
            yield key,route
    yield from owned_routes(data,paths)


def created_owner_routes(records,paths):
    """Find canonical interface streams of owners created in the same packet."""
    for oid,row in records.items():
        if row['kind'] not in OWNED_KINDS:continue
        directory=PurePosixPath(row['path']).with_suffix('')
        for suffix,route in native_streams.routes(row['kind']).items():
            path=(directory/route['path']).as_posix()
            if route['codec']=='CommandInterface' and path in paths:
                yield oid+suffix,dict(owner_id=oid,kind=row['kind'],codec=route['codec'],path=path)


def opaque_registered_routes(data,paths,source,platform):
    """Prove canonical interface paths of owners without an exported declaration."""
    if source is None:return {}
    folders={metadata_structure.folder(kind) for kind in OWNED_KINDS}
    definitions={path[:-len(OWNED_SUFFIX)]+'.xml' for path in paths
                 if path.endswith(OWNED_SUFFIX) and path.partition('/')[0] in folders}
    if not definitions:return {}
    classes={metadata_identifiers.class_id(kind) for kind in OWNED_KINDS}
    chains=[native_owner_paths.owner_chain(data,oid) for oid,row in data['objects'].items()
            if row['definition'] is None and row['class_id'] in classes]
    if not chains:return {}
    result={};matched=set()
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid,kind,name,declaration in native_owner_paths.declarations(data,read,platform,chains,definitions,
                label='Command interface'):
            suffix,=(suffix for suffix,rule in native_streams.routes(kind).items() if rule['codec']=='CommandInterface')
            key=oid+suffix;path=declaration[:-4]+OWNED_SUFFIX
            if path in matched:raise ValueError('Ambiguous native command interface path: '+path)
            result[key]=dict(owner_id=oid,kind=kind,owner_name=name,declaration=declaration,
                             codec='CommandInterface',path=path,opaque=True)
            matched.add(path)
    return result


def opaque_routes(data,paths,source,platform):
    result=opaque_registered_routes(data,paths,source,platform)
    for key,route in result.items():
        path=route['path'];oid=route['owner_id']
        entry=data['entries'].get(key);file=data['files'].get(path)
        if entry is not None and (entry['owner_id']!=oid or entry['status']!='supported' or entry['outputs']!=[path]):
            raise ValueError('Canonical command interface slot is already occupied: '+path)
        if bool(entry)!=bool(file) or file and file['owner_ids']!=[oid]:
            raise ValueError('Ambiguous native command interface path: '+path)
    return result


def routes(data,frozen,working,snapshot,source,platform,additions,opaque=None):
    if source is None:return {}
    hidden=any(row['definition'] is None for row in data['objects'].values())
    root=data['root_id']
    candidates={}
    known=native_owner_paths.root_resource_routes(data) if hidden else {}
    known.update(owned_routes(data,snapshot.keys()))
    known.update(opaque or {})
    for key,route in {**known,**additions}.items():
        path=route['path']
        if route['codec']!='CommandInterface' or path not in snapshot or (route['owner_id']==root and not hidden):continue
        previous=data['files'].get(path)
        if previous is not None and snapshot[path]['sha256']==previous['sha256']:continue
        old=frozen_bytes(frozen,path,previous) if previous is not None else None
        target=frozen_bytes(working,path,snapshot[path])
        if old is None or not xml_compare.file_equal(path,old,target):candidates[key]=(route,old,target)
    return prove_routes(data,source,platform,candidates)


def prove_routes(data,source,platform,candidates):
    """Prove the native context of submitted or inferred interface files."""
    if not candidates:return {}
    hidden=any(row['definition'] is None for row in data['objects'].values())
    root=data['root_id']
    result={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for key,(route,old,target) in candidates.items():
            original={}
            if hidden and old is not None:
                links,selectors=native_resource_references.command_interface_slots(read(key)[1])
                existing=defaultdict(set)
                for code,value in selectors:existing[value].add(code)
                original=bindings(data,read,platform,old,(links,existing))
            intended=bindings(data,read,platform,target) if hidden else {}
            if original or intended or route['owner_id']!=root:
                result[key]=dict(route,before=original,after=intended)
    return result


def compiler_input(raw,proved):
    """Translate typed interface references, preserving the submitted XML."""
    if not proved:return raw
    text=raw.decode('utf-8-sig');root,scopes=xml_namespaces.parse(text)
    found=set()
    for slot,node,attribute,selector in xml_metadata_references.command_interface_slots(root):
        row=proved.get(selector)
        if row is None or row['slot']!=slot:continue
        value=row['reference_id']
        if slot=='Command':
            code,=row['codes']
            value=str(code)+':'+value
        if attribute:node.set(attribute,value)
        else:node.text=value
        found.add(selector)
    if found!=proved.keys():raise ValueError('Command interface binding has no corresponding XML selector')
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def verify_bindings(data,target_data,source,target,platform,plans,objects,projected):
    """Return only command ownership proved in each native image and repository graph."""
    from crs_tools.metadata import native_commands
    from crs_tools.metadata import native_object_profiles

    result=[]
    for coverage,cf,context,side in ((data,source,objects,'before'),(target_data,target,projected,'after')):
        owners={};named={};confirmed=set()
        with cf_records.open_cf_records(cf,file_backed=True) as read:
            for key,plan in plans.items():
                if not plan[side]:continue
                links,selectors=native_resource_references.command_interface_slots(read(key)[1])
                for selector,row in plan[side].items():
                    owner=row['owner_id'];value=row['reference_id'];metadata=context.get(owner)
                    if metadata is None or owner not in coverage['objects']:
                        raise ValueError('Command interface dependency is unavailable: '+owner)
                    body=metadata[0]
                    registration=coverage['objects'][owner]
                    if (native.val(body[2])!=registration['class_id'] or native.val(body[3])!=registration['parent_id']
                            or native.val(body[9])!=row['owner_name']):
                        raise ValueError('Command interface dependency differs from the native graph: '+selector)
                    slot=row['slot']
                    if slot=='Command' and not {(code,value) for code in row['codes']}<=selectors:
                        raise ValueError('Native command interface omitted its verified command selector: '+selector)
                    if slot!='Command' and (row['kind']!=slot or value not in links[slot]):
                        raise ValueError('Native command interface omitted its verified '+slot+' reference: '+selector)
                    if owner not in confirmed:
                        path=row['path']
                        chain=native_owner_paths.owner_chain(coverage,owner)
                        match=(owner,row['kind'],row['owner_name'],path)
                        if list(native_owner_paths.declarations(coverage,read,platform,[chain],{path},
                                label='Command interface'))!=[match]:
                            raise ValueError('Native command interface dependency path changed: '+selector)
                        confirmed.add(owner)
                    if 'name' in row:
                        if owner not in named:
                            documents=native.Parser(read(owner)[1].decode('utf-8-sig')).documents()
                            named[owner]=native_commands.names(documents[0],native_object_profiles.layout(row['kind'],platform))
                        if named[owner].get(value)!=row['name'] or value not in {native.val(atom) for atom in body[13][1:]}:
                            raise ValueError('Native command interface inline command identity changed: '+selector)
                    elif value!=owner:raise ValueError('Native command interface dependency identity changed: '+selector)
                    if owners.setdefault(value,owner)!=owner:raise ValueError('Ambiguous native interface UUID: '+selector)
        result.append(owners)
    return result


def inline_root_commands(data,read,platform,xml,command_ids,affected,expected,*,hidden_only=False):
    """Resolve whole XML command selectors against registered native owners."""
    from crs_tools.metadata import compiled_graph
    from crs_tools.metadata import native_commands
    from crs_tools.metadata import native_object_profiles as profiles

    if command_ids is not None and not command_ids:return {}
    wanted={}
    for label,_ in xml_metadata_references.read(xml.decode('utf-8-sig'))[0]:
        parts=label.split('.')
        if len(parts)==4 and parts[2]=='Command' and parts[0] in profiles.profiles():
            kind,owner,_,name=parts
            wanted.setdefault((kind,owner),set()).add(name)
    if not wanted:return {}
    layouts={kind:profiles.layout(kind,platform) for kind,_ in wanted}
    paths={metadata_structure.folder(kind)+'/'+owner+'.xml' for kind,owner in wanted}
    classes={metadata_identifiers.class_id(kind):kind for kind in layouts}
    suffixes={rule['module_suffix'] for layout in layouts.values() for rule in layout.get('command_collections',{}).values()}
    hinted={data['entries'][key]['owner_id'] for value in command_ids or () for suffix in suffixes
            if (key:=value+suffix) in data['entries']}
    candidates={}
    for oid,row in data['objects'].items():
        kind=classes.get(row['class_id']);definition=row['definition']
        if (kind and row['parent_id']==data['root_id'] and oid not in affected
                and (not hidden_only or definition is None)
                and (definition is None or (kind,definition['name']) in wanted)):
            candidates[oid]=native_owner_paths.owner_chain(data,oid)

    result={}
    def collect(owners):
        chains=[candidates[oid] for oid in sorted(owners) if candidates[oid]]
        for oid,kind,owner,path in native_owner_paths.declarations(data,read,platform,chains,paths,label='Root interface command'):
            names=wanted[kind,owner]
            body=native.Parser(read(oid)[1].decode('utf-8-sig')).documents()[0]
            submitted=None
            if path in expected:
                submitted=compiled_graph.named_features(dict(node=ET.fromstring(expected[path])[0]))
            for value,name in native_commands.names(body,layouts[kind]).items():
                if (command_ids is not None and value not in command_ids) or name not in names:continue
                if submitted is not None and submitted.get(((MD+'Command',name),))!=value:continue
                proof=dict(owner_id=oid,kind=kind,owner_name=owner,name=name)
                if result.setdefault(value,proof)!=proof:raise ValueError('Ambiguous native inline command owner: '+value)
    collect(candidates.keys()&hinted)
    if command_ids is None or command_ids-result.keys():collect(candidates.keys()-hinted)
    return result
