"""Read native inline command features and owned stream versions."""
from functools import lru_cache
from uuid import UUID

import native_metadata as s
from native_inline import at


def common_group_atom(documents, *, allow_empty=False):
    """Locate the group's UUID in the verified CommonCommand body layout."""
    layout=(((),3,'1'),((1,),2,'2'),((1,1),3,'1'),((1,1,2),13,'9'),((1,1,2,7),2,'1'))
    if len(documents)!=1:
        raise ValueError('Invalid native CommonCommand documents')
    body,=documents
    for path,size,marker in layout:
        row=at(body,path)
        if (not isinstance(row,list) or len(row)!=size or not isinstance(row[0],s.Atom)
                or row[0].quoted or s.val(row[0])!=marker):
            raise ValueError('Unsupported native CommonCommand group layout')
    group=at(body,(1,1,2,7,1))
    if (not isinstance(group,s.Atom) or group.quoted or str(UUID(s.val(group)))!=s.val(group)
            or s.val(group)==s.ZERO and not allow_empty):
        raise ValueError('Invalid native CommonCommand group reference')
    return group


@lru_cache(maxsize=1)
def owner_profiles():
    """Map schema and repository owner names to verified command layouts."""
    import metadata_structure

    return {name: row['runtime_name']
            for row in metadata_structure.classes().values()
            if any(child['xml_name'] == 'Command' and child['native']['status'] == 'verified_profile'
                   for child in row['collections'])
            for name in (row['xml_name'], row['runtime_name'])}


def owner_names(documents, oid, owner_name, kind, platform, *, metadata=None):
    """Bind the owner name and UUID before reading its command identities."""
    import compiled_graph
    import native_object_profiles

    body, = documents
    compiled_graph.common_identity(documents, oid, owner_name)
    layout = native_object_profiles.layout(owner_profiles()[kind], platform)
    if not layout.get('command_collections'):
        raise ValueError('Missing native command collection layout: '+kind)
    return checked_names(body, layout, metadata)


def verified_inline_commands(index, owner):
    from partial_command_interfaces import declared_inline_commands

    record=index.inventory[owner]
    if record['kind'] not in owner_profiles():
        return {}
    body=s.Parser(index.image[owner].decode('utf-8-sig')).documents()
    names=owner_names(body,owner,record['name'],record['kind'],index.platform)
    return {oid:name for oid,name in declared_inline_commands(record).items() if names.get(oid)==name}


def features(body,layout):
    return [s.val(at(entry,profile['id_path'])) for profile in layout.get('command_collections',{}).values() for entry in body[profile['slot']][2:]]


def streams(body,layout):
    return {s.val(at(entry,profile['id_path'])):s.val(at(entry,profile['id_path']))+profile['module_suffix'] for profile in layout.get('command_collections',{}).values() for entry in body[profile['slot']][2:]}


def validate_collections(body,layout):
    template=s.Parser(layout['template']).documents()[0] if layout.get('command_collections') else None
    for rule in layout.get('command_collections',{}).values():
        row=body[rule['slot']]
        if (not isinstance(row,list) or len(row)<2 or s.val(row[0])!=s.val(template[rule['slot']][0])
                or s.val(row[1])!=str(len(row)-2)):raise ValueError('Invalid owner command collection')
    commands=features(body,layout)
    if len(set(commands))!=len(commands):raise ValueError('Duplicate owner command UUID')


def names(body,layout):
    """Read exact names from validated native inline command collections."""
    validate_collections(body,layout)
    result={}
    for rule in layout.get('command_collections',{}).values():
        for entry in body[rule['slot']][2:]:
            name=at(entry,rule['common_path'])[2]
            if not isinstance(name,s.Atom) or not name.quoted:raise ValueError('Invalid native inline command name')
            result[s.val(at(entry,rule['id_path']))]=s.val(name)
    return result


def checked_names(body, layout, metadata=None):
    """Verify unique names and, when available, the owner's feature map."""
    import native_streams

    labels = names(body, layout)
    if metadata is not None and labels.keys() - (native_streams.identities(metadata) - {s.val(metadata[1])}):
        raise ValueError('Command stream owner is absent from the feature map')
    if len({name.casefold() for name in labels.values()}) != len(labels):
        raise ValueError('Ambiguous native inline command names')
    return labels


def named_module_streams(body, layout, metadata=None):
    labels = checked_names(body, layout, metadata)
    stream_keys = streams(body, layout)
    return {name: stream_keys[oid] for oid, name in labels.items()}


def preserve_owner_streams(docs,oid,body,kind,platform):
    """Retain owner files and modules proven to belong to its inline commands."""
    import native_object_profiles as profiles
    import packet_builder
    layout=profiles.layout(kind,platform) if kind in profiles.profiles() else {}
    validate_collections(body,layout)
    owned=streams(body,layout)
    owner_features=docs[0][13]
    if (not owner_features or s.val(owner_features[0])!=str(len(owner_features)-1)
            or len({s.val(value) for value in owner_features[1:]})!=len(owner_features)-1):raise ValueError('Invalid owner feature map')
    if set(owned)-{s.val(value) for value in owner_features[1:]}:raise ValueError('Command stream owner is absent from the feature map')
    return packet_builder.preserve_external_versions(docs,oid,owned.values())
