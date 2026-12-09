"""Recover Task declarations whose stored templates prevent stock export."""

from xml.etree import ElementTree as ET

import compiled_graph
import export_coverage
import metadata_structure
import native_metadata as native
import native_object_reader
import object_view_context
from native_collections import splice


def project(raw, oid):
    text = raw.decode('utf-8-sig')
    docs = native.Parser(text).documents()
    if len(docs) != 1:
        return None
    body = docs[0]
    if (not isinstance(body, list) or len(body) != 9 or native.render(body[0]) != '1'
            or native.render(body[2]) != '6' or not isinstance(body[1], list)
            or len(body[1]) != 52 or native.render(body[1][0]) != '33'):
        return None
    collection, = (row for row in metadata_structure.profile('Task')['collections']
                   if row['xml_name'] == 'Template' and row['storage'] == 'stored_name')
    group = body[3]
    cls = collection['item_class_id']
    if not isinstance(group, list) or len(group) < 3 or native.render(group[0]) != cls:
        return None
    registered = native_object_reader.stored_collections(body, 'Task')[cls]
    name = native.val(compiled_graph.common_identity(docs, oid)[2])
    if not name.isidentifier():
        raise ValueError('Invalid native Task name')
    projected = splice(raw, text, [(group.start, group.end, '{'+cls+',0}')])
    return projected, (oid, name, dict(class_id=cls, tag='Template', ids=registered))


def indexed_bindings(proof, read, directory, rows):
    from native_export_recovery import output_bytes

    oid, name, collection = proof
    descriptions = {}
    for key in collection['ids']:
        row = rows.get(key, {})
        if row.get('disposition') != 'supported':
            raise ValueError('Task template declaration is unavailable')
        docs = native.Parser(read(key)[1].decode('utf-8-sig')).documents()
        child = native.val(compiled_graph.common_identity(docs, key)[2])
        if not child.isidentifier():
            raise ValueError('Invalid native Task template name')
        path = f'Tasks/{name}/Templates/{child}.xml'
        if row['outputs'] != [path]:
            raise ValueError('Task template was exported outside its native owner')
        export_coverage.declaration_node(ET.fromstring(output_bytes(directory, path)), key, 'Template', child)
        descriptions[key] = dict(class_id=collection['class_id'], parent_id=oid, name=child)
    return (*proof, descriptions)


def assemble_bundle(output, path, declared, proof):
    from native_export_recovery import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered Task output differs from expected path')
    oid, name, collection, descriptions = proof
    raw = output_bytes(output, path)
    export_coverage.declaration_node(ET.fromstring(raw), oid, 'Task', name)
    return {path: object_view_context.bind_children(raw, oid, [collection], descriptions)}
