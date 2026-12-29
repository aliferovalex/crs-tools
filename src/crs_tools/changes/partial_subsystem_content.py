"""Use verified native registrations to compile complete Subsystem Content."""
from collections import defaultdict

from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_structure
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_streams
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


CONTENT=xml_qnames.MD+'Properties/'+xml_qnames.MD+'Content'
ITEM='{'+xml_namespaces.READABLE+'}Item'


def interface_keys(plans):
    suffix,=(suffix for suffix,route in native_streams.routes('Subsystem').items()
             if route['codec']=='CommandInterface')
    return {oid+suffix for oid in plans}


def items(tree,scopes):
    content=tree[0].find(CONTENT)
    if content is None:return
    for index,node in enumerate(content.findall(ITEM)):
        kind=node.get(xml_qnames.XSI+'type')
        if kind and node.text and xml_qnames.qname(kind,scopes[node])==(xml_namespaces.READABLE,'MDObjectRef'):
            yield index,node,node.text.strip()


def positions(raw):
    tree,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    result=defaultdict(list)
    for index,_,name in items(tree,scopes):result[name].append(index)
    return result


def project_names(names, oid, body, old, target):
    """Refresh typed Content paths after checking their original native positions."""
    old_root, old_fields, old_scopes = old
    new_root, _, new_scopes = target
    candidates = [(index, node, label) for index, node, label in items(old_root, old_scopes)
                  if label in names.renamed and not names.old[label][2]]
    if not candidates:
        return {}, {}
    documents = native.Parser(body.decode('utf-8-sig')).documents()
    owner_name = old_fields.findtext(xml_qnames.MD+'Properties/'+xml_qnames.MD+'Name')
    native_identity.common_identity(documents, oid, owner_name)
    order = [value for value, _ in native_object_reader.subsystem_content_atoms(documents)]
    submitted = {label for _, _, label in items(new_root, new_scopes)}
    original, renames = {}, {}
    for index, node, label in candidates:
        if index >= len(order) or not (final := names.change(label, {order[index]})):
            continue
        if {label, final} <= submitted:
            continue
        original[node] = final
        renames[label] = final
    effective = {node: renames[label] for _, node, label in items(new_root, new_scopes) if label in renames}
    return original, effective


def verify_positions(raw,proofs,*,legacy=False):
    if not proofs:return
    values=native_object_reader.subsystem_content(raw,legacy=legacy)
    for name,row in proofs.items():
        if any(not 0<=index<len(values) or values[index]!=row['owner_id'] for index in row['positions']):
            raise ValueError('Native Subsystem Content differs at the registered position: '+name)


def qualify_form_references(raw, read_body, resolve):
    """Expand shortened compiler labels only at their proven native positions."""
    text = raw.decode('utf-8-sig')
    tree, scopes = xml_namespaces.parse(text)
    if len(tree) != 1 or tree[0].tag != xml_qnames.MD+'Subsystem':
        return raw
    entries = list(items(tree,scopes))
    shortened = [(position,node,value) for position,node,value in entries if value.startswith('Form.')]
    if not shortened:
        return raw
    order = native_object_reader.subsystem_content(read_body())
    if [position for position,_,_ in entries] != list(range(len(order))):
        return raw
    changed = False
    for position,node,value in shortened:
        qualified = resolve(order[position])
        if qualified is not None and value == 'Form.'+qualified.rsplit('.',1)[-1]:
            node.text = qualified
            changed = True
    return xml_namespaces.render(tree,text,scopes).encode('utf-8') if changed else raw


def complete_rebindings(data,source,platform,target,prior,new_rows,read_body,replacements):
    """Rebind untouched complete declarations through their proven native positions."""
    needles=[oid.encode('ascii') for oid in replacements]
    candidates={}; references={}
    for oid in target:
        body=read_body(oid)
        lower=body.lower()
        if not any(needle in lower for needle in needles):
            continue
        retired=set(native_object_reader.subsystem_content(body))&replacements.keys()
        if retired:
            references[oid]=retired
            candidates[oid]=dict(target[oid],raw=prior(oid)['raw'])
    proofs=routes(data,source,platform,candidates,prior,{},new_rows,include_unchanged=True)
    if proofs.keys()!=candidates.keys():
        raise ValueError('Missing proof for an unchanged Subsystem Content replacement')
    bodies={}
    for oid,proof in proofs.items():
        changes={}
        for name,old in proof['before'].items():
            target_id=replacements.get(old['owner_id'])
            if target_id is None:
                continue
            new=proof['after'].get(name,{})
            if new.get('owner_id')!=target_id or new['positions']!=old['positions']:
                raise ValueError('Unchanged Subsystem Content differs from its replacement registration: '+name)
            changes[old['owner_id']]=target_id
        if changes.keys()!=references[oid]:
            raise ValueError('Incomplete proof for an unchanged Subsystem Content replacement')
        bodies[oid]=rebind_native(read_body(oid),changes)
        verify_positions(bodies[oid],proof['after'])
    return bodies


def native_retargets(data,source,platform,replacements,excluded):
    """Find the retired object UUIDs in native-only owners' typed Content."""
    from crs_tools.metadata.metadata_identifiers import class_id

    if not replacements:return {}
    cls=class_id('Subsystem')
    search=[oid.encode('ascii') for oid in replacements]
    candidates={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid,row in data['objects'].items():
            if row['class_id']!=cls or row['definition'] is not None or oid in excluded:continue
            raw=read(oid)[1]
            lower=raw.lower()
            if not any(value in lower for value in search):continue
            refs=set(native_object_reader.subsystem_content(raw))&replacements.keys()
            if refs:candidates[oid]={old:replacements[old][0] for old in sorted(refs)}
        chains=[native_owner_paths.owner_chain(data,oid) for oid in sorted(candidates)]
        routes={oid:dict(owner_id=oid,owner_name=name,path=path,references=candidates[oid])
                for oid,kind,name,path in native_owner_paths.declarations(
                    data,read,platform,chains,None,label='Subsystem Content') if kind=='Subsystem'}
    if routes.keys()!=candidates.keys():
        raise ValueError('Native Subsystem Content has an unverified owner')
    return routes


def rebind_native(raw,replacements):
    """Replace only the UUID tokens at verified Content positions."""
    text=raw.decode('utf-8-sig')
    atoms=native_object_reader.subsystem_content_atoms(native.Parser(text).documents())
    if not replacements.keys()<={value for value,_ in atoms}:
        raise ValueError('Native Subsystem Content replacement source is missing')
    matches=[(atom.start,atom.value,replacements[value]) for value,atom in atoms if value in replacements]
    prefix=raw[:3] if raw.startswith(b'\xef\xbb\xbf') else b''
    parts=[]
    start=0
    for position,value,target in matches:
        parts.extend((text[start:position],target))
        start=position+len(value)
    parts.append(text[start:])
    return prefix+''.join(parts).encode('utf-8')


def external_form_name(data, oid, definition):
    kinds=[kind for _,kind,_ in native_owner_paths.owner_chain(data,oid)]
    if kinds[:1]!=['ExternalDataSource'] or kinds[-1:]!=['Form']:
        return None
    parts=definition['path'].removesuffix('.xml').split('/')
    if len(parts)!=2*len(kinds) or parts[::2]!=[metadata_structure.folder(kind) for kind in kinds] or parts[-1]!=definition['name']:
        raise ValueError('Noncanonical path of an external form declaration')
    return '.'.join(item for pair in zip(kinds,parts[1::2]) for item in pair)


def external_form_moves(data, relocated, names):
    """Translate a submitted final path to the claimed source form."""
    moves={}
    for oid,move in relocated.items():
        new=external_form_name(data,oid,move['after'])
        if new in names:
            if new in moves:raise ValueError('Ambiguous final external form name: '+new)
            moves[new]=(oid,external_form_name(data,oid,move['before']),move['after'])
    return moves


def routes(data,source,platform,target,prior,relocated,new_rows,*,include_unchanged=False):
    if source is None:return {}
    candidates={};names=set()
    for oid,row in target.items():
        if row['kind']!='Subsystem':continue
        old=prior(oid)['raw'] if oid in data['objects'] else None
        if old is not None and not include_unchanged and xml_compare.file_equal(row['path'],old,row['raw']):continue
        before=positions(old) if old is not None else {}
        after=positions(row['raw'])
        if before or after:
            candidates[oid]=(row['path'],before,after)
            names.update(before);names.update(after)
    if not candidates:return {}
    # A readable external descendant still needs a native UUID in the
    # temporary declaration: the stock bootstrap cannot build Table/Cube.
    external={name for name in names if name.startswith('ExternalDataSource.')}
    if not external and all(row['definition'] is not None for row in data['objects'].values()):return {}
    moves=external_form_moves(data,relocated,external) if external else {}
    created={}
    if external and new_rows:
        final_inventory=dict(data,objects=data['objects']|new_rows)
        for oid,row in new_rows.items():
            definition=row['definition']
            if definition['kind']!='Form':continue
            name=external_form_name(final_inventory,oid,definition)
            if name in external:
                if name in created or name in moves:
                    raise ValueError('Ambiguous final external form name: '+name)
                created[name]=dict(definition,owner_id=oid)
    result={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        registered=native_owner_paths.registered_names(data,read,platform,names-external,label='Subsystem Content')
        registered.update(native_owner_paths.registered_names(data,read,platform,external|{old for _,old,_ in moves.values()},
            label='Subsystem Content',include_represented=True))
        final=registered|created
        for name,(owner,old,definition) in moves.items():
            if registered.get(old,{}).get('owner_id')!=owner:
                raise ValueError('Relocated external form differs from its native registration: '+old)
            final[name]=dict(definition,owner_id=owner)
        for oid,(path,old,new) in candidates.items():
            before={name:dict(registered[name],positions=old[name]) for name in old.keys()&registered.keys()}
            after={name:dict(final[name],positions=new[name]) for name in new.keys()&final.keys()}
            if before:verify_positions(read(oid)[1],before)
            if before or after:result[oid]=dict(path=path,before=before,after=after)
    return result


def compiler_inputs(files,plans):
    result=files
    for row in plans.values():
        path=row['path'];proof=row['after']
        if path not in files or not proof:continue
        raw=files[path];text=raw.decode('utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        used=defaultdict(list)
        for index,node,name in items(tree,scopes):
            if name in proof:
                node.text=proof[name]['owner_id'];used[name].append(index)
        if used!={name:entry['positions'] for name,entry in proof.items()}:
            raise ValueError('Subsystem Content positions differ from the whole declaration')
        if result is files:result=dict(files)
        result[path]=xml_namespaces.render(tree,text,scopes).encode('utf-8')
    return result


def verify_bindings(data,target_data,source,target,platform,plans,objects,projected):
    result=[]
    for coverage,cf,context,side in ((data,source,objects,'before'),(target_data,target,projected,'after')):
        checked={};bound={}
        with cf_records.open_cf_records(cf,file_backed=True) as read:
            for oid,plan in plans.items():
                proofs=plan[side]
                if not proofs:continue
                raw=read(oid)[1];metadata=context[oid][0]
                native_identity.common_identity(native.Parser(raw.decode('utf-8-sig')).documents(),oid,native.val(metadata[9]))
                verify_positions(raw,proofs)
                for name,row in proofs.items():
                    target_id=row['owner_id'];registered=coverage['objects'].get(target_id)
                    if registered is None or target_id not in context:
                        raise ValueError('Subsystem Content dependency is no longer registered: '+name)
                    body=context[target_id][0]
                    if tuple(native.val(body[slot]) for slot in (2,3,9))!=(registered['class_id'],registered['parent_id'],row['name']):
                        raise ValueError('Subsystem Content dependency differs from the native graph: '+name)
                    if target_id not in checked:
                        chain=native_owner_paths.owner_chain(coverage,target_id)
                        actual=list(native_owner_paths.declarations(coverage,read,platform,[chain],{row['path']},
                            label='Subsystem Content'))
                        if actual!=[(target_id,row['kind'],row['name'],row['path'])]:
                            raise ValueError('Subsystem Content native path changed: '+name)
                        checked[target_id]=row['path']
                    elif checked[target_id]!=row['path']:
                        raise ValueError('Subsystem Content dependency has conflicting paths: '+name)
                    bound[target_id]=target_id
        result.append(bound)
    return result
