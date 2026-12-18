"""Resolve registered type owners for projected declaration exports."""

from functools import lru_cache
from types import SimpleNamespace
from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.metadata.native_object_profiles import generated_layout
from crs_tools.metadata.native_object_profiles import common_path
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import native_references
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_type_text


@lru_cache(maxsize=1)
def direct_reference_profiles():
    registered = {row['item_class_id'] for row in metadata_structure.profile('Configuration')['collections']
                  if row.get('storage')=='stored_name' and row.get('item_class_id')}
    result = {}
    for kind in native_object_profiles.profiles():
        reference = native_object_profiles.reference_type(kind)
        if reference is not None and reference[1]=='Ref' and len(native_object_profiles.generated_owner_chain(kind))==1:
            class_id = metadata_identifiers.class_id(kind)
            if class_id in registered:
                result[class_id] = kind,'cfg:'+reference[0],reference[1]
    return result


def is_direct_reference(alias):
    prefix,_,name = alias.partition('.')
    return name.isidentifier() and any(prefix==row[1] for row in direct_reference_profiles().values())


def shape(node, size, marker):
    return isinstance(node, list) and len(node) == size and native.render(node[0]) == marker


def name_of(common, oid):
    if native_identity.common_identity_uuid(common) != oid:
        raise ValueError('Native declaration identity differs from its stored UUID')
    name = common[2]
    if not isinstance(name, native.Atom) or not name.quoted or not name.value.isidentifier():
        raise ValueError('Invalid native declaration name')
    return name.value


def type_id(node):
    value = native.render(node)
    if value == native.ZERO or str(UUID(value)) != value:
        raise ValueError('Invalid native type UUID')
    return value


def reference(member):
    return type_id(member[1]) if shape(member, 2, '"#"') else None


def registered_type_sets(read, root, available, platform, wanted, *, include_extension=False):
    body = native.Parser(read(root).decode('utf-8-sig')).documents()
    children = native_configuration_reader.stored_collections(body, root, platform, include_extension=include_extension)
    owners = children.get(metadata_identifiers.class_id('DefinedType'), ())
    names = {}
    seen = set()
    needles = tuple(value.encode() for value in wanted)
    for oid in set(owners) & available:
        raw = read(oid)
        if not any(value in raw for value in needles):
            continue
        documents = native.Parser(raw.decode('utf-8-sig')).documents()
        if len(documents) != 1 or not shape(documents[0], 3, '1'):
            continue
        header = documents[0][1]
        if not shape(header, 5, '0') or native.render(documents[0][2]) != '0':
            continue
        identity = type_id(header[1])
        if identity not in wanted:
            continue
        name = name_of(header[3], oid)
        if len({oid, identity, type_id(header[2])}) != 3 or identity in names or name.casefold() in seen:
            raise ValueError('Ambiguous native defined type identity')
        seen.add(name.casefold())
        names[identity] = 'cfg:DefinedType.'+name
    return names


def registered_direct_references(read, root, available, platform, wanted, *, include_extension=False):
    body = native.Parser(read(root).decode('utf-8-sig')).documents()
    children = native_configuration_reader.stored_collections(body, root, platform, include_extension=include_extension)
    names = {}
    seen = set()
    needles = tuple(value.encode() for value in wanted)
    for class_id,(kind,prefix,category) in direct_reference_profiles().items():
        owners = set(children.get(class_id, ())) & available
        if not owners:
            continue
        layout = native_object_profiles.layout(kind,platform)
        categories = layout.get('generated_categories',('Object','Ref','Selection','List','Manager'))
        index = categories.index(category)*2
        for oid in owners:
            raw = read(oid)
            if not any(value in raw for value in needles):
                continue
            try:
                doc, = native.Parser(raw.decode('utf-8-sig')).documents()
                measured = generated_layout(doc,layout)
                common = native_at(doc,common_path(measured))
                name = name_of(common,oid)
                identity = native_references.generated_ids(raw,SimpleNamespace(object_id=oid,name=name),layout)[index]
            except (ValueError,IndexError,TypeError):
                continue
            if identity not in wanted:
                continue
            alias = prefix+'.'+name
            if identity in names or alias.casefold() in seen:
                raise ValueError('Ambiguous native direct reference type')
            seen.add(alias.casefold())
            names[identity] = alias
    return names


def split_alternatives(pattern, known_types):
    kept, removed = [], []
    for index, member in enumerate(pattern[1:]):
        alias = known_types.get(reference(member))
        if alias is None:
            kept.append(member)
        else:
            removed.append((index, alias))
    if len({alias for _, alias in removed}) != len(removed):
        raise ValueError('Repeated defined type in native declaration')
    return kept, removed


def restore_alternatives(field, kept, removed):
    if (len(field) < kept or any(node.tag not in xml_compare.TYPE_DECLARATIONS for node in field[:kept])
            or any(node.tag not in xml_compare.TYPE_QUALIFIERS for node in field[kept:])):
        raise ValueError('Projected XML types differ from native pattern')
    for index, alias in removed:
        value = ET.Element(xml_type_text.Q+'TypeSet', {'xmlns:cfg': xml_type_text.CONFIG_NAMESPACE})
        value.text = alias
        field.insert(index, value)
    # Designer groups ordinary types before named sets, with qualifiers last.
    count = kept+len(removed)
    field[:] = sorted(field[:count], key=lambda node: node.tag) + field[count:]
