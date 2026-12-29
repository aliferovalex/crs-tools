"""Read inline metadata feature UUIDs and their scopes."""
from crs_tools.formats import native_metadata as s


# These profiles describe reading historical registrations only. They do
# not authorize compiling a declaration or changing its native collections.
_HISTORY_COMMANDS = {
    'BusinessProcess': (5, '7a3e533c-f232-40d5-a932-6a311d2480bf', {('30',49)}),
    'ExchangePlan': (7, 'd5207c64-11d5-4d46-bba2-55b7b07ff4eb',
                     {('37',51),('36',50),('35',49),('33',46)}),
}


def has_inventory_layout(kind):
    return kind in _HISTORY_COMMANDS


def inventory_layout(body, kind, platform):
    """Extend the reader, without changing the shared cached write profiles."""
    from crs_tools.metadata import native_inline, native_tabular
    from crs_tools.metadata import metadata_structure, native_object_profiles

    layout = native_object_profiles.layout(metadata_structure.profile(kind)['runtime_name'], platform)
    if kind not in _HISTORY_COMMANDS:
        return layout
    slot, cls, headers = _HISTORY_COMMANDS[kind]
    if (not platform.startswith('8.3.27.') or len(body) != 8 or s.render(body[0]) != '1'
            or s.render(body[2]) != '5' or not isinstance(body[1],list) or not body[1]
            or (s.render(body[1][0]),len(body[1])) not in headers):
        raise ValueError('Unsupported historical declaration layout: '+kind)
    for rule in layout['inline_collections'].values():
        native_inline.entries(body, dict(rule, collection_id=rule['class_id']))
    native_tabular.collection(body,kind)
    tabular = dict(slot=native_tabular.layout(kind)['slot'],kind=kind)
    # Command headers carry both a stream identity and a metadata identity.
    command = dict(slot=slot,collection_id=cls,id_path=[0,1,3,1,1],module_suffix='.2')
    for item in native_inline.entries(body,command):
        try:
            key = native_inline.at(item,command['id_path'])
            declared = native_inline.at(item,[0,1,3,2,9,1,2])
        except (IndexError,TypeError) as exc:
            raise ValueError('Invalid historical command layout') from exc
        if not isinstance(key,s.Atom) or key.quoted or s.render(key) != s.render(declared):
            raise ValueError('Contradictory historical command identity')
    return dict(layout,tabular_collections={'TabularSection':tabular},command_collections={'Command':command})


def attribute_id(entry):
    return s.val(entry[0][1][1][1][1][2])


def attribute_pattern(entry):
    """Return Type from a native attribute or tabular column."""
    pattern=entry[0][1][1][2]
    if not isinstance(pattern,list) or not pattern or s.render(pattern[0])!='"Pattern"':
        raise ValueError('Unsupported native inline Type field: '+attribute_id(entry))
    return pattern


def data_entry_uuid(entry,group,rule=None):
    """Return the direct entry UUID for a native inline collection."""
    if rule is not None:
        from crs_tools.metadata import native_inline

        return s.val(native_inline.at(entry,rule['id_path']))
    if group in ('Attribute','Dimension','Resource'):
        return attribute_id(entry)
    if group=='TabularSection':
        from crs_tools.metadata import native_tabular

        return s.val(native_tabular.common(entry)[1][2])
    raise ValueError('Unsupported native data row: '+group)


def features(body,layout):
    result=[attribute_id(entry) for profile in layout.get('inline_collections',{}).values() for entry in body[profile['slot']][2:]]
    from crs_tools.metadata import native_tabular as tabular
    for profile in layout.get('tabular_collections',{}).values():
        for entry in body[profile['slot']][2:]:result.extend(tabular.feature_ids(entry))
    from crs_tools.metadata import native_inline
    for rule in layout.get('structured_collections',{}).values():
        for entry in native_inline.entries(body,rule):result.extend(oid for oid,_ in native_inline.identities(entry,rule))
    from crs_tools.metadata import native_commands as commands
    result.extend(commands.features(body,layout))
    if len(set(result))!=len(result):raise ValueError('Duplicate inline feature UUID')
    return result


def scopes(body,layout):
    result={attribute_id(entry):name for name,profile in layout.get('inline_collections',{}).items()
            for entry in body[profile['slot']][2:]}
    from crs_tools.metadata import native_tabular as tabular
    for name,profile in layout.get('tabular_collections',{}).items():
        for entry in body[profile['slot']][2:]:
            oid=s.val(tabular.common(entry)[1][2]);result[oid]=name
            for attr in tabular.attributes(entry):result[attribute_id(attr)]=name+'.'+oid
    from crs_tools.metadata import native_inline
    for rule in layout.get('structured_collections',{}).values():
        for entry in native_inline.entries(body,rule):result.update(native_inline.identities(entry,rule))
    for name,profile in layout.get('command_collections',{}).items():
        for entry in body[profile['slot']][2:]:result[s.val(native_inline.at(entry,profile['id_path']))]=name
    return result
