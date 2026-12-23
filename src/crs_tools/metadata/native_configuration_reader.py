"""Read native configuration common properties and contained type UUIDs."""
import uuid
from crs_tools.metadata import metadata_identifiers as identifiers
from crs_tools.metadata import native_identity
from crs_tools.runtime import platform_profiles as platforms
from crs_tools.formats.native_metadata import Atom, ZERO, val


ROOT_CLASS = identifiers.class_id('Configuration')


BASIC_FEATURE = "b3b0b503-7bab-411e-bf30-7a7c0925a441"


PROPERTY_SLOTS = {'NamePrefix': 42, 'Vendor': 14, 'Version': 15, 'UpdateCatalogAddress': 16}
# ibcmd-rs 0.7.0 writes NamePrefix to slot 2 in a temporary Configuration.
COMPILER_NAME_PREFIX_SLOT = 2
ROOT_SCALARS = {
    'NamePrefix': ((PROPERTY_SLOTS['NamePrefix'],), None),
    'Vendor': ((PROPERTY_SLOTS['Vendor'],), None),
    'ConfigurationExtensionPurpose': ((44,), {'Patch': '0', 'Customization': '1', 'AddOn': '2'}),
    'ConfigurationExtensionCompatibilityMode': ((26,43), {}),
    'DefaultRunMode': ((21,), {'OrdinaryApplication': '0', 'ManagedApplication': '1', 'Auto': '2'}),
    'KeepMappingToExtendedConfigurationObjectsByIDs': ((49,), {'false': '0', 'true': '1'}),
}
COMPATIBILITY_MODE = 'ConfigurationExtensionCompatibilityMode'
TEXT_PROPERTY_NAMES = frozenset(PROPERTY_SLOTS) | {'Comment'}
DEFAULT_LANGUAGE_SLOT = 10
DEFAULT_ROLE_SLOT = 12
DEFAULT_ROLES_SLOT = 39
SETTINGS_STORAGE_SLOTS = {
    'CommonSettingsStorage': 22,
    'ReportsUserSettingsStorage': 23,
    'FormDataSettingsStorage': 25,
}
DYNAMIC_LIST_SETTINGS_STORAGE_SLOT = 34


ROOT_FEATURE_CLASS = identifiers.group_id('General')


def stored_collections(documents,object_id,platform,*,include_extension=False):
    """Read schema-declared class/count/UUID collections without fixed slots."""
    from crs_tools.metadata import metadata_structure
    structural_common_properties(documents,object_id,platform,include_extension=include_extension)
    classes={row['item_class_id'] for row in metadata_structure.profile('Configuration')['collections']
             if row['storage']=='stored_name' and row.get('item_class_id')}
    result={};seen=set()
    def walk(node):
        if not isinstance(node,list):return
        if node and isinstance(node[0],Atom) and val(node[0]) in classes:
            key=val(node[0])
            if key in result or len(node)<2 or not isinstance(node[1],Atom) or val(node[1])!=str(len(node)-2):
                raise ValueError('Invalid native configuration child collection')
            values=[]
            for child in node[2:]:
                if not isinstance(child,Atom):raise ValueError('Invalid configuration child UUID')
                oid=str(uuid.UUID(val(child)))
                if oid==ZERO or oid in seen:raise ValueError('Duplicate/zero configuration child UUID')
                seen.add(oid);values.append(oid)
            result[key]=values
            return
        for child in node:walk(child)
    walk(documents)
    return result


def contained_objects(documents,object_id,platform,*,include_extension=False):
    """Read actual contained feature UUIDs from the verified root body."""
    common=structural_common_properties(documents,object_id,platform,include_extension=include_extension)
    result={ROOT_FEATURE_CLASS:val(common[1][2]).lower()}
    def ids(node):
        found=[]
        if isinstance(node,list):
            if len(node)==3 and all(isinstance(item,Atom) for item in node) and [val(item) for item in node[:2]]==['1','0']:
                found.append(str(uuid.UUID(val(node[2]))))
            for child in node:found.extend(ids(child))
        return found
    for group in documents[0][3:]:
        if not isinstance(group,list) or len(group)!=2 or not isinstance(group[0],Atom) or val(group[0])==ROOT_FEATURE_CLASS:continue
        found=ids(group[1])
        if len(found)==1:
            key=str(uuid.UUID(val(group[0])))
            if key in result:raise ValueError('Duplicate Configuration contained class')
            result[key]=found[0]
    return result


def extension_registrations(common):
    """Recognize the counted UUID/value list before the extension terminator."""
    return native_identity.extension_registration_target(common)==ZERO


def _legacy_common_layout(common, *, include_extension):
    # A counted registration block is also nine fields long when the count is zero.
    if len(common) == 9:
        marker = common[5]
        if not isinstance(marker, Atom) or val(marker) != '1':
            return True
    return include_extension and extension_registrations(common)


def common_properties(node, object_id, platform='8.5.4.1878', *, include_extension=False):
    # Configuration stores common properties under its feature ID, not root UUID.
    if (len(node) != 1 or not isinstance(node[0], list) or len(node[0]) < 2
            or val(node[0][0]) != "2" or not isinstance(node[0][1], list)
            or len(node[0][1]) != 1 or val(node[0][1][0]).lower() != object_id.lower()):
        raise ValueError("Object content UUID does not match the Configuration root")
    if platforms.legacy(platform):
        props = configuration_properties(node, platform)
        wrapper = props[1]
        if not isinstance(wrapper, list) or len(wrapper) != 2 or val(wrapper[0]) != '0':
            raise ValueError('Unsupported 8.5.1 common properties wrapper')
        common = wrapper[1]
        if (not isinstance(common,list) or not _legacy_common_layout(common,include_extension=include_extension)
                or not isinstance(common[0],Atom) or val(common[0])!='3'
                or not isinstance(common[1], list) or len(common[1]) != 3
                or [val(v) for v in common[1][:2]] != ['1', '0']
                or not isinstance(common[4], Atom) or not common[4].quoted):
            raise ValueError('Unsupported 8.5.1 common properties layout')
        if str(uuid.UUID(val(common[1][2]))) == ZERO:
            raise ValueError('Zero common properties UUID')
        return common
    found = []
    def walk(n):
        if not isinstance(n, list):
            return
        if (len(n) >= 5 and isinstance(n[0], Atom) and val(n[0]) == "4"
                and isinstance(n[1], list) and len(n[1]) == 3
                and all(isinstance(x, Atom) for x in n[1])
                and [val(x) for x in n[1]][:2] == ["1", "0"]
                and val(n[1][2]).lower() == BASIC_FEATURE):
            found.append(n)
        for child in n:
            walk(child)
    walk(node)
    if len(found) != 1 or not isinstance(found[0][4], Atom) or not found[0][4].quoted:
        raise ValueError("Unsupported common properties layout")
    return found[0]


def configuration_properties(documents, platform='8.5.4.1878'):
    groups = [g for g in documents[0][3:] if isinstance(g, list) and len(g) == 2
              and isinstance(g[0], Atom) and val(g[0]) == ROOT_FEATURE_CLASS]
    if len(groups) != 1:
        raise ValueError('Unsupported Configuration feature layout')
    outer = groups[0][1]
    if len(outer) < 2 or val(outer[0]) != '1' or not isinstance(outer[1], list):
        raise ValueError('Unsupported Configuration feature version')
    props = outer[1]
    count, length = platforms.configuration_layout(platform)
    if len(props) != length or val(props[0]) != str(count):
        raise ValueError('Unsupported Configuration property layout for ' + platform)
    for index in PROPERTY_SLOTS.values():
        if not isinstance(props[index], Atom) or not props[index].quoted:
            raise ValueError('Unsupported string property layout')
    return props


def reference_properties(documents, object_id, platform, *, include_extension=False):
    props = retained_properties(documents,object_id,include_extension=include_extension)
    return props if props is not None else configuration_properties(documents, platform)


def version85_interface_field(documents, object_id, platform):
    """Recognize the Designer-confirmed InterfaceCompatibilityMode pair, not other layouts."""
    if platforms.version_parts(platform)[:3] != (8, 5, 1):
        return None
    try:
        common_properties(documents, object_id, platform)
        props = configuration_properties(documents, platform)
    except (ValueError, IndexError):
        return None
    pair = props[38], props[62]
    if all(isinstance(node, Atom) and not node.quoted for node in pair) and tuple(map(val, pair)) == ('3', '5'):
        return pair[1]
    return None


def settings_storage_assignments(documents, object_id, platform):
    """Read settings storage references in the measured Configuration envelope."""
    structural_common_properties(documents, object_id, platform)
    props = reference_properties(documents, object_id, platform)
    if len(props) != 77 or val(props[0]) != '76':
        return {}
    return {name: reference_identity(props[index], 'Invalid native Configuration '+name)
            for name, index in SETTINGS_STORAGE_SLOTS.items()}


def dynamic_list_settings_storage_field(documents, object_id, platform):
    """Return the independently verified assignment slot in revision 76."""
    structural_common_properties(documents, object_id, platform)
    props = reference_properties(documents, object_id, platform)
    if len(props) != 77 or val(props[0]) != '76':
        return None
    field = props[DYNAMIC_LIST_SETTINGS_STORAGE_SLOT]
    reference_identity(field, 'Invalid native DynamicListsUserSettingsStorage')
    return field


def normalize_text_property(value):
    return value.replace('\r\n', '\n').replace('\r', '\n')


def text_property_fields(documents, object_id, platform, *, compiler_projection=False, include_extension=False):
    """Return quoted atoms for the measured editable root text properties."""
    if not platforms.legacy(platform):
        return {}
    props = reference_properties(documents,object_id,platform,include_extension=include_extension)
    common = structural_common_properties(documents,object_id,platform,include_extension=include_extension)
    fields = {name: props[slot] for name, slot in PROPERTY_SLOTS.items()}
    if compiler_projection:
        fields['NamePrefix'] = props[COMPILER_NAME_PREFIX_SLOT]
    fields['Comment'] = common[4]
    return {name: node for name, node in fields.items() if isinstance(node, Atom) and node.quoted}


def reference_identity(node, error):
    if not isinstance(node, Atom) or node.quoted:
        raise ValueError(error)
    try:
        result = str(uuid.UUID(val(node)))
    except ValueError:
        raise ValueError(error) from None
    if result != val(node).lower():
        raise ValueError(error)
    return result


def default_language_field(documents, object_id, platform, *, include_extension=False):
    """Return the nullable language UUID and the native scalar that encodes it."""
    node = reference_properties(documents,object_id,platform,include_extension=include_extension)[DEFAULT_LANGUAGE_SLOT]
    language = reference_identity(node, 'Invalid native Configuration DefaultLanguage')
    return (None if language == ZERO else language), node


def default_roles(documents, object_id, platform):
    """Read the ordered typed role references and verify their legacy scalar."""
    return default_role_fields(documents, object_id, platform)[0]


def default_role_fields(documents, object_id, platform):
    """Return validated role identities with the exact native fields that encode them."""
    props = reference_properties(documents, object_id, platform)
    roles = props[DEFAULT_ROLES_SLOT]
    reference_type = identifiers.value_type_id('MDObjectRef')
    error = 'Invalid native Configuration DefaultRoles'

    def plain(node, value):
        return isinstance(node, Atom) and not node.quoted and val(node) == value

    if (not isinstance(roles, list) or len(roles) < 2 or not plain(roles[0], '0')
            or not plain(roles[1], str(len(roles) - 2))):
        raise ValueError(error)
    result = []
    for role in roles[2:]:
        if (not isinstance(role, list) or len(role) != 3 or not isinstance(role[0], Atom)
                or not role[0].quoted or val(role[0]) != '#'
                or reference_identity(role[1], error) != reference_type or not isinstance(role[2], list)
                or len(role[2]) != 2 or not plain(role[2][0], '1')):
            raise ValueError(error)
        result.append(reference_identity(role[2][1], error))
    if ZERO in result or len(set(result)) != len(result):
        raise ValueError(error)
    if reference_identity(props[DEFAULT_ROLE_SLOT], error) != (result[0] if result else ZERO):
        raise ValueError('Native Configuration default role scalar differs from DefaultRoles')
    return tuple(result), props[DEFAULT_ROLE_SLOT], roles


def retained_properties(documents,object_id,*,include_extension=False):
    """Verify the common identity in the known retained root envelopes."""
    if (len(documents)!=1 or not isinstance(documents[0],list) or len(documents[0])<4
            or not isinstance(documents[0][0],Atom) or val(documents[0][0])!='2'
            or not isinstance(documents[0][1],list) or len(documents[0][1])!=1
            or not isinstance(documents[0][1][0],Atom) or val(documents[0][1][0]).lower()!=object_id.lower()):
        raise ValueError('Configuration root UUID mismatch')
    groups=[g for g in documents[0][3:] if isinstance(g,list) and len(g)==2
            and isinstance(g[0],Atom) and val(g[0])==ROOT_FEATURE_CLASS]
    if len(groups)!=1:raise ValueError('Unsupported Configuration version feature')
    outer=groups[0][1]
    if (not isinstance(outer,list) or len(outer)<2 or not isinstance(outer[0],Atom)
            or val(outer[0])!='1' or not isinstance(outer[1],list)):
        raise ValueError('Unsupported Configuration feature wrapper')
    props=outer[1]
    registered_only = (include_extension and len(props) in (55,56) and isinstance(props[0],Atom)
                       and (val(props[0]),len(props)) in {('62',55),('63',56)})
    common_size=0
    if len(props)==61 and isinstance(props[0],Atom) and val(props[0])=='68':
        common_size=9
    elif len(props)==60 and isinstance(props[0],Atom) and val(props[0])=='67':
        # Main configurations also use this envelope. Only extensions can have a long common block.
        common_size=31 if include_extension else 9
    if common_size or registered_only:
        wrapper=props[1]
        if (not isinstance(wrapper,list) or len(wrapper)!=2 or not isinstance(wrapper[0],Atom)
                or val(wrapper[0])!='0' or not isinstance(wrapper[1],list)):
            raise ValueError('Invalid retained Configuration common wrapper')
        common=wrapper[1]
        if registered_only:
            valid_layout = extension_registrations(common)
        elif common_size == 9 or len(common) == 9:
            valid_layout = _legacy_common_layout(common, include_extension=include_extension)
        elif len(common)>5 and isinstance(common[5],Atom) and val(common[5])=='1':
            valid_layout = extension_registrations(common)
        else:
            valid_layout = len(common) == common_size
        if (not valid_layout
                or not isinstance(common[0],Atom) or val(common[0])!='3'
                or not isinstance(common[1],list) or len(common[1])!=3
                or not all(isinstance(value,Atom) for value in common[1])
                or [val(v) for v in common[1][:2]]!=['1','0']
                or str(uuid.UUID(val(common[1][2])))==ZERO
                or not isinstance(common[4],Atom) or not common[4].quoted):
            raise ValueError('Invalid retained Configuration identity')
        return props
    return None


def structural_common_properties(documents,object_id,platform,*,include_extension=False):
    """Read the common identity for structural checks of older roots."""
    if platforms.legacy(platform):
        retained=retained_properties(documents,object_id,include_extension=include_extension)
        if retained is not None:return retained[1][1]
    return common_properties(documents,object_id,platform,include_extension=include_extension)


def configuration_version(documents,object_id,platform):
    """Read the version also in retained roots whose property tail is opaque."""
    props=retained_properties(documents,object_id,include_extension=True)
    if props is None:
        common_properties(documents,object_id,platform,include_extension=True)
        props=configuration_properties(documents,platform)
    value=props[PROPERTY_SLOTS['Version']]
    if not isinstance(value,Atom) or not value.quoted:raise ValueError('Configuration Version is not a string')
    return val(value)
