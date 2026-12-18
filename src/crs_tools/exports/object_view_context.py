"""Read view dependencies and bind stored child names; never encode native bodies."""
import uuid
from xml.etree import ElementTree as E
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata import native_object_reader
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_streams
from crs_tools.formats import xml_namespaces


METADATA_OBJECT_REFERENCE = '157fa490-4ce9-11d4-9415-008048da11f9'


def filter_content_references(record):
    """The version-14 criterion stores Content as typed metadata UUIDs."""
    header = record[1]
    if not isinstance(header, list) or len(header) != 13 or s.val(header[0]) != '14':
        return set()
    content = header[6]
    if (not isinstance(content, list) or len(content) < 2
            or [s.val(row) for row in content[:2]] != ['0', str(len(content) - 2)]):
        raise ValueError('Invalid native filter criterion content')
    result = set()
    for row in content[2:]:
        if (not isinstance(row, list) or len(row) != 3 or s.val(row[0]) != '#'
                or s.val(row[1]) != METADATA_OBJECT_REFERENCE or not isinstance(row[2], list)
                or len(row[2]) != 2 or s.val(row[2][0]) != '1'):
            raise ValueError('Invalid native filter criterion content reference')
        result.add(str(uuid.UUID(s.val(row[2][1]))))
    return result


def reference_owners(metadata, identities):
    """Resolve required identities to unique stored owners in a coherent graph."""
    identities = set(identities)
    owners = {}
    if not identities:
        return set()
    for key, row in metadata:
        for identity in identities & native_streams.identities(row):
            if identity in owners:
                raise ValueError('Metadata reference has multiple native owners: ' + identity)
            owners[identity] = key
    if missing := identities - owners.keys():
        raise ValueError('Metadata reference owner is absent from the native graph: ' + min(missing))
    return set(owners.values())


def plan(body, oid, kind, platform, *, relations=None, include_extension=False):
    kind = 'Form' if kind.endswith('Form') and kind != 'CommonForm' else kind
    profile = metadata_structure.profile(kind)
    documents = s.Parser(body.decode('utf-8-sig')).documents()
    if kind == 'Configuration':
        groups = native_configuration_reader.stored_collections(documents, oid, platform, include_extension=include_extension)
    else:
        groups = native_object_reader.stored_collections(documents[0], kind)
    rules = {row['item_class_id']: row for row in profile['collections']
             if row['storage'] == 'stored_name' and row.get('item_class_id')}
    collections = [dict(class_id=key, tag=rules[key]['xml_name'], ids=values) for key, values in groups.items()]
    references = set()
    constants = set(metadata_identifiers.class_labels()) | {s.ZERO, oid}
    def visit(node):
        if isinstance(node, list):
            # Ownership UUIDs are names to resolve, not bodies to download.
            if node and isinstance(node[0], s.Atom) and s.val(node[0]) in groups:
                return
            for child in node: visit(child)
        elif isinstance(node, s.Atom):
            if node.quoted: return  # Comments and other string literals are not links.
            try: value = str(uuid.UUID(s.val(node)))
            except ValueError: return
            if value not in constants: references.add(value)
    visit(documents)
    if relations:
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata import metadata_type_sets
        named = metadata_type_references.type_ids(documents).difference(metadata_type_sets.profile().values())
        if named:
            # A generated TypeId is distinct from its repository owner's UUID.
            references.update(key for key, flag in relations.items() if flag == 0 and key != oid)
    result=dict(collections=collections, references=sorted(references))
    from crs_tools.metadata import native_values

    if any(native_values.native_value_pairs(documents)):
        result['named_value_context']=True
    if kind=='FilterCriterion' and (items:=filter_content_references(documents[0])):
        result['feature_references']=sorted(items)
    return result


def bind_children(raw, oid, collection_plan, descriptions):
    """ibcmd renders properties; history descriptors supply stored child names.

    Keep inline children and all compiler properties unchanged. A missing or
    contradictory name is a conversion failure, never an empty child list.
    """
    if not collection_plan: return raw
    original = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(original)
    owners = [node for node in root if node.get('uuid') == oid]
    if len(owners) != 1: raise ValueError('Selected XML owner missing')
    owner = owners[0]; q = owner.tag[:owner.tag.rfind('}')+1]
    expected = {}; order = []
    for group in collection_plan:
        names = []
        for child_id in group['ids']:
            child = descriptions.get(child_id)
            if child is None: raise ValueError('Missing stored child name: '+child_id)
            if (child['class_id'], child['parent_id']) != (group['class_id'], oid):
                raise ValueError('Stored child class/parent differs from native declaration')
            name = child['name']
            if not isinstance(name, str) or not name or name in names:
                raise ValueError('Invalid or duplicate stored child name')
            names.append(name)
        if group['tag'] in expected: raise ValueError('Duplicate child collection tag')
        expected[group['tag']] = names; order.append(group['tag'])
    children = owner.find(q+'ChildObjects')
    if children is None:
        if not any(expected.values()): return xml_namespaces.render(root, original, scopes).encode('utf-8')
        children = E.SubElement(owner, q+'ChildObjects')
    existing = {}
    for child in list(children):
        tag = child.tag.removeprefix(q)
        if child.tag != q+tag or tag not in expected: continue
        name = child.text or ''
        if child.attrib or len(child) or name not in expected[tag] or name in existing.setdefault(tag, set()):
            raise ValueError('Compiler child list contradicts native declarations')
        existing[tag].add(name); children.remove(child)
    for tag in order:
        for name in expected[tag]: E.SubElement(children, q+tag).text = name
    schema_order={row['xml_name']:i for i,row in enumerate(metadata_structure.profile(owner.tag.removeprefix(q))['collections'])}
    if any(child.tag.removeprefix(q) not in schema_order for child in children):
        raise ValueError('Unknown metadata child collection while binding stored names')
    children[:]=sorted(children,key=lambda child:schema_order[child.tag.removeprefix(q)])
    return xml_namespaces.render(root, original, scopes).encode('utf-8')
