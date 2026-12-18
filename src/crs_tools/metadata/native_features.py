"""Read inline metadata feature UUIDs and their scopes."""
from crs_tools.formats import native_metadata as s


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
