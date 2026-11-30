"""Verify collection edits and renames for a root without exported XML."""
import json
from xml.etree import ElementTree as E

import bootstrap_context
import compiled_graph
import configuration_export as export
import ibcmd_backend
import metadata_structure
import native_collections
import xml_namespaces


PLAN_FILE='Configuration.Children.json'


def classes():
    return {row['xml_name']:row['item_class_id'] for row in metadata_structure.profile('Configuration')['collections']
            if row['storage']=='stored_name' and row.get('item_class_id')}


def children(data):
    root=data['root_id']
    return {oid:row['class_id'] for oid,row in data['objects'].items() if row['parent_id']==root}


def source_groups(data,source,platform):
    root=data['root_id'];ownership=children(data)
    original=ibcmd_backend.read_records(source,{root})[root]
    _,groups,_=native_collections.groups(original,root,'Configuration',platform,ownership.values())
    if {oid:cls for cls,members in groups.items() for oid in members}!=ownership:
        raise ValueError('Source native collections differ from coherent child ownership')
    return groups


def template(data,source,platform):
    groups=source_groups(data,source,platform)
    return dict(schema=1,collections={kind:dict(before=groups[cls],after=list(groups[cls]))
        for kind,cls in classes().items() if cls in groups})


def read(data,source,platform,raw):
    import commit_artifacts
    root=data['root_id']
    if data['objects'][root]['definition'] is not None:
        raise ValueError('Use Configuration.xml when its source declaration is available')
    value=commit_artifacts.decode(raw)
    supported=classes()
    if (not isinstance(value,dict) or value.keys()!={'schema','collections'} or type(value['schema']) is not int
            or value['schema']!=1 or not isinstance(value['collections'],dict) or value['collections'].keys()-supported.keys()):
        raise ValueError('Invalid root collection plan')
    groups=source_groups(data,source,platform)
    changes={}
    for kind,entry in value['collections'].items():
        cls=supported[kind]
        if not isinstance(entry,dict) or entry.keys()!={'before','after'}:
            raise ValueError('Root collection plan requires before and after UUID lists: '+kind)
        for members in entry.values():
            if (not isinstance(members,list) or any(not isinstance(oid,str) or compiled_graph.identifier(oid)!=oid for oid in members)
                    or len(set(members))!=len(members)):
                raise ValueError('Invalid or duplicate root child UUID: '+kind)
        if cls not in groups:raise ValueError('Source root lacks a requested stored collection slot: '+kind)
        if groups[cls]==entry['after']:continue
        if groups[cls]!=entry['before']:raise ValueError('Root collection changed since the plan was written: '+kind)
        changes[kind]=entry
    return changes


def replacements(changes):
    identifiers=classes()
    return {identifiers[kind]:entry['after'] for kind,entry in changes.items()}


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


def prove_renames(data,source,platform,renamed,changes,new):
    """Bind renamed top-level UUIDs and check final names by native class."""
    import native_metadata as native

    groups=source_groups(data,source,platform);slots=replacements(changes)
    affected={data['objects'][oid]['class_id'] for oid in renamed}
    positions={oid:position for cls in affected for position,oid in enumerate(groups.get(cls,()))}
    if set(renamed)-positions.keys():raise ValueError('Renamed member is absent from its native root collection')
    final={cls:slots.get(cls,groups[cls]) for cls in affected}
    hidden={oid for members in final.values() for oid in members
            if oid in data['objects'] and data['objects'][oid]['definition'] is None}
    raws=ibcmd_backend.read_records(source,set(renamed)|hidden)
    names={}
    for oid,raw in raws.items():
        docs=native.Parser(raw.decode('utf-8-sig')).documents()
        node=compiled_graph.common_identity(docs,oid,renamed[oid]['before']['name'] if oid in renamed else None)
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
    import native_metadata as native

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


def diff(changes):
    from object_changes import file_diff

    def representation(version):
        value={kind:entry[version] for kind,entry in sorted(changes.items())}
        return (json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode('utf-8')

    return file_diff(representation('before'),representation('after'),PLAN_FILE)


def context(data,frozen,bodies,inputs,source,platform,changes,*,owners,preserve_classes,streams=(),added_streams=None,carried_collections=None):
    """Build with complete changed registrations while leaving other groups as context."""
    from partial_resource_files import ROOT_RESOURCE_PLAN,opaque_root_routes
    root=data['root_id'];body=ibcmd_backend.read_records(source,{root})[root]
    virtual,files=bootstrap_context.root_context_inputs(data,body,platform,
        {name:raw for name,raw in inputs.items() if name not in (PLAN_FILE,ROOT_RESOURCE_PLAN)},with_dependencies=True)
    raw=files['Configuration.xml'].decode('utf-8')
    xml,scopes=xml_namespaces.parse(raw);children_node=xml[0].find(export.Q+'ChildObjects')
    children_node[:]=[node for node in children_node if node.tag.removeprefix(export.Q) not in changes]
    required=set(owners or ())
    for kind,entry in changes.items():
        for oid in entry['after']:
            definition=data['objects'][oid]['definition']
            if definition is None:continue
            E.SubElement(children_node,export.Q+kind).text=definition['name']
            required.add(oid)
    files['Configuration.xml']=xml_namespaces.render(xml,raw,scopes).encode('utf-8')
    routes={**opaque_root_routes(data),**(added_streams or {})}
    project_subsystems=any(routes[key]['codec'] in ('CommandInterface','StandaloneContent') for key in streams)
    return bootstrap_context.build(virtual,frozen,bodies,files,owners=required,preserve_classes=preserve_classes,
        project_subsystems=project_subsystems,carried_collections=carried_collections,source=source,platform=platform)
