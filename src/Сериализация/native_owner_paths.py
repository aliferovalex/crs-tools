"""Verify resource owner paths against the CF's registered object collections."""

import base64
from collections import defaultdict
from functools import lru_cache
from uuid import UUID
from xml.etree import ElementTree as ET

import compiled_graph
import configuration_export as export
import external_data
import metadata_structure
import native_configuration_reader
import native_metadata as native
import native_object_reader


@lru_cache(maxsize=1)
def stored_kinds():
    return {(row['owner'],row['class_id']):row['item'] for row in metadata_structure.stored_routes() if row['class_id']}


def owner_chain(data,oid):
    root=data.get('root_id');objects=data['objects']
    pending=[];seen=set()
    while oid!=root:
        if oid in seen or oid not in objects:return ()
        seen.add(oid)
        row=objects[oid];pending.append((oid,row['class_id']))
        oid=row['parent_id']
    kind='Configuration';chain=[]
    for oid,cls in reversed(pending):
        kind=stored_kinds().get((kind,cls))
        if kind is None:return ()
        chain.append((oid,kind,cls))
    return tuple(chain)


def file_kind(data,oid,path):
    parts=path.split('/')
    chain=owner_chain(data,oid)
    if not chain or parts[:-2:2]!=[export.folder(kind) for _,kind,_ in chain]:return None
    return chain[-1][1]


def declarations(data,read,platform,chains,paths,*,root_body=None,label):
    """Resolve declarations from exact native names and parent registrations."""
    from partial_structure import stored_path

    root=data['root_id']
    components=[path[:-4].split('/') for path in paths] if paths is not None else []
    prefixes={'/'.join(parts[:end])+'.xml' for parts in components for end in range(2,len(parts)+1,2)}

    @lru_cache(maxsize=128)
    def documents(oid):
        raw=root_body if oid==root and root_body is not None else read(oid)[1]
        return native.Parser(raw.decode('utf-8-sig')).documents()

    @lru_cache(maxsize=128)
    def name(oid):
        return native.val(compiled_graph.common_identity(documents(oid),oid)[2])

    @lru_cache(maxsize=128)
    def groups(oid,kind):
        if oid==root:return native_configuration_reader.stored_collections(documents(oid),root,platform)
        return native_object_reader.stored_collections(documents(oid),kind)

    for chain in chains:
        if not chain:continue
        parent_kind='Configuration';declaration='Configuration.xml'
        for oid,kind,_ in chain:
            declaration=stored_path(parent_kind,declaration,kind,name(oid))
            if paths is not None and declaration not in prefixes:break
            parent_kind=kind
        if paths is not None and declaration not in paths:continue
        parent=data['root_id'];parent_kind='Configuration'
        for child,child_kind,cls in chain:
            if child not in groups(parent,parent_kind).get(cls,()):
                raise ValueError(label+' owner is missing from native parent registration: '+child)
            parent=child;parent_kind=child_kind
        yield oid,kind,name(oid),declaration


def registered_owners(context,keys,*,label):
    """Check all requested native paths with one body batch and shared parent parsing."""
    data=context.data
    chains={key:owner_chain(data,key) for key in sorted(keys)}
    if not chains:return {}
    expected=[]
    for key in chains:
        definition=data['objects'][key]['definition']
        if not definition:raise ValueError(label+' has no canonical metadata path: '+key)
        expected.append((key,definition['kind'],definition['name'],definition['path']))
    context.load_bodies(chains)
    actual=list(declarations(data,lambda oid:(None,context.read({oid})[oid]),
        context.request['platform'],chains.values(),{row[3] for row in expected},label=label))
    if actual!=expected:
        raise ValueError(label+' differs from its native registration')
    return {key:'.'.join(kind+'.'+data['objects'][oid]['definition']['name'] for oid,kind,_ in chain)
            for key,chain in chains.items()}


def registered_names(data,read,platform,names,*,label,include_represented=False):
    """Resolve qualified names whose complete native registration path is known."""
    routes=stored_kinds()
    permitted={(parent,kind) for (parent,_),kind in routes.items()}
    classes={kind:set() for kind in routes.values()}
    for (_,class_id),kind in routes.items():classes[kind].add(class_id)
    paths={}
    for selector in names:
        parts=selector.split('.')
        if len(parts)%2:continue
        parent='Configuration';components=[]
        for kind,name in zip(parts[::2],parts[1::2]):
            if (parent,kind) not in permitted or not name or any(char in name for char in '/\\:'):break
            components.extend((export.folder(kind),name))
            parent=kind
        else:
            path='/'.join(components)+'.xml'
            if paths.setdefault(path,(selector,parent))!=(selector,parent):
                raise ValueError('Ambiguous native reference path: '+selector)
    if not paths:return {}
    if not include_represented:
        for row in data['objects'].values():
            if definition:=row['definition']:paths.pop(definition['path'],None)
    if not paths:return {}
    wanted={class_id for _,kind in paths.values() for class_id in classes[kind]}
    chains=[owner_chain(data,oid) for oid,row in data['objects'].items()
            if row['class_id'] in wanted and (include_represented or row['definition'] is None)]
    result={}
    for oid,kind,name,path in declarations(data,read,platform,chains,paths,label=label):
        selector,_=paths[path];proof=dict(owner_id=oid,kind=kind,name=name,path=path)
        if result.setdefault(selector,proof)!=proof:
            raise ValueError('Ambiguous native reference name: '+selector)
    return result


def retained_resource_routes(data,paths,source,platform,*,kind,codec):
    """Find an existing whole resource on a verified owner without XML."""
    import cf_records
    import native_streams
    from metadata_identifiers import class_id

    if source is None or not paths:return {}
    cls=class_id(kind)
    chains=[owner_chain(data,oid) for oid,row in data['objects'].items()
            if row['definition'] is None and row['class_id']==cls]
    if not chains:return {}
    (suffix,rule),=((suffix,row) for suffix,row in native_streams.routes(kind).items() if row['codec']==codec)
    ending='/'+rule['path']
    wanted={name[:-len(ending)]+'.xml' for name in paths & data['files'].keys()
            if name.startswith(export.folder(kind)+'/') and name.endswith(ending)}
    if not wanted:return {}
    result={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid,owner_kind,name,declaration in declarations(data,read,platform,chains,wanted,label=codec):
            key=oid+suffix;path=declaration[:-4]+ending
            entry=data['entries'].get(key);file=data['files'][path]
            if (owner_kind!=kind or not entry or entry['owner_id']!=oid or entry['status']!='supported'
                    or entry['outputs']!=[path] or file['owner_ids']!=[oid]):
                raise ValueError('Native resource source ownership differs: '+path)
            result[key]=dict(owner_id=oid,owner_name=name,kind=kind,declaration=declaration,
                             codec=codec,path=path,opaque=True)
    return result


def verify_current_ancestors(data,routes,rows,state,objects,*,label):
    for route in routes.values():
        parts=route['path'].split('/')
        for index,(oid,_,_) in enumerate(owner_chain(data,route['owner_id'])[:-1]):
            name=parts[index*2+1]
            if rows.get(oid)!=state['objects'].get(oid) or native.val(objects[oid][0][9])!=name:
                raise ValueError('Current '+label+' ancestor differs from the native CF: '+oid)


def write_generated_types(node,kind,name,oid,raw,layout):
    """Write compiler context using generated identity pairs from the source body."""
    from types import SimpleNamespace
    import native_object_profiles
    import native_references

    identities=native_references.generated_ids(raw,SimpleNamespace(object_id=oid,name=name),layout)
    categories=layout.get('generated_categories',('Object','Ref','Selection','List','Manager'))
    if len(identities)!=2*len(categories):raise ValueError('Incomplete native generated identities')
    info=ET.SubElement(node,export.Q+'InternalInfo')
    for category,type_id,value_id in zip(categories,identities[::2],identities[1::2]):
        entry=ET.SubElement(info,compiled_graph.XR+'GeneratedType',
            name=native_object_profiles.generated_name(kind,category,name),category=category)
        ET.SubElement(entry,compiled_graph.XR+'TypeId').text=type_id
        ET.SubElement(entry,compiled_graph.XR+'ValueId').text=value_id
    return info


def compiler_resource_owners(data,inputs,source,platform,routes,*,read_records=None):
    """Supply temporary compiler declarations for verified native resource owners."""
    from platform_profiles import version_parts
    import cf_records
    import native_object_profiles

    if not routes:return data,inputs
    files=dict(inputs);objects=dict(data['objects'])
    q=export.Q;version='2.20' if version_parts(platform)[:2]<=(8,3) else '2.21'
    owners={}
    for route in routes.values():
        oid=route['owner_id'];name=route['owner_name'];kind=route['kind'];path=route['declaration']
        if objects[oid]['definition'] is not None or path in files or path in data['files']:
            raise ValueError('Temporary resource owner overlaps a source declaration: '+path)
        objects[oid]=dict(objects[oid],definition=dict(kind=kind,name=name,path=path))
        owners[oid]=objects[oid]['definition']
    registered=defaultdict(list)
    for row in objects.values():
        definition=row['definition']
        if row['parent_id'] in owners and definition is not None:
            registered[row['parent_id']].append((definition['kind'],definition['name']))
    generated={oid for oid,row in owners.items() if row['kind']=='ExchangePlan'}
    bodies=(read_records(generated) if read_records is not None else
            cf_records.read_records(source,generated)) if generated else {}
    for oid,row in owners.items():
        kind=row['kind']
        tree=ET.Element(q+'MetaDataObject',version=version)
        owner=ET.SubElement(tree,q+kind,uuid=oid)
        defaults={}
        if oid in bodies:
            layout=native_object_profiles.layout(kind,platform)
            info=write_generated_types(owner,kind,row['name'],oid,bodies[oid],layout)
            header=native.Parser(bodies[oid].decode('utf-8-sig')).documents()[0][1]
            node=header[layout['this_node_slot']]
            if not isinstance(node,native.Atom) or node.quoted:
                raise ValueError('Invalid native exchange plan node identity')
            ET.SubElement(info,compiled_graph.XR+'ThisNode').text=str(UUID(native.val(node)))
            defaults=layout['resource_context_defaults']
        props=ET.SubElement(owner,q+'Properties')
        ET.SubElement(props,q+'Name').text=row['name']
        for name,value in defaults.items():ET.SubElement(props,q+name).text=value
        if kind=='CommonCommand':
            for name,value in (('Group','FormCommandBarImportant'),('Representation','Auto'),
                               ('ParameterUseMode','Single'),('OnMainServerUnavalableBehavior','Auto')):
                ET.SubElement(props,q+name).text=value
        if registered[oid]:
            children=ET.SubElement(owner,q+'ChildObjects')
            for child,name in sorted(registered[oid]):ET.SubElement(children,q+child).text=name
        files[row['path']]=ET.tostring(tree,encoding='utf-8',xml_declaration=True)
    return dict(data,objects=objects),files


def verify_snapshot(key,route,frame,snapshot,before,after,*,label):
    oid=route['owner_id']
    if before[oid]!=after[oid]:
        raise ValueError(label+' preparation must preserve the native owner body')
    verify_stream_snapshot(key,route,frame,snapshot,before.get(key),label=label)


def verify_stream_snapshot(key,route,frame,snapshot,raw,*,label):
    oid=route['owner_id']
    if native.val(frame.metadata[9])!=route['path'].split('/')[-3]:
        raise ValueError('Current '+label+' owner name differs from the native CF: '+oid)
    payload=external_data.extract_many(native.decode_storage(snapshot),{oid},partial_externals=True)[oid]
    saved=next((native.inflate(base64.b64decode(row['data'],validate=True))
                for row in payload['externals'] if row['name']==key),None)
    if saved!=raw:
        raise ValueError('Changed '+label+' stream needs a matching current payload: '+key)
