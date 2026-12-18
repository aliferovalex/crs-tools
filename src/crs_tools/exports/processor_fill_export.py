"""Read verified empty DesignTimeRef values in DataProcessor table columns."""

from crs_tools.exports import export_coverage
from crs_tools.metadata.metadata_identifiers import value_type_id
from crs_tools.metadata.forms import native_form_profiles
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_tabular
from crs_tools.formats import xml_namespaces
from crs_tools.formats.native_metadata import splice
from crs_tools.exports.owner_declaration_export import inline_identity
from crs_tools.formats.xml_qnames import XSD, XSI, qname


Q = export_coverage.Q
DESIGN_TIME_REF = value_type_id('DesignTimeRef')
EMPTY_REF = f'{{"#",{DESIGN_TIME_REF},{{0,{native.ZERO},{native.ZERO}}}}}'


def tabular_attribute(entry):
    if not isinstance(entry, list) or len(entry) != 2 or not isinstance(entry[0], list) or len(entry[0]) != 2:
        raise ValueError('Unsupported DataProcessor tabular attribute wrapper')
    wrapper, tail = entry
    code, payload = wrapper
    if (native.render(code) != '0' or native.render(tail) != '0'
            or not isinstance(payload, list) or len(payload) != 23 or native.render(payload[0]) != '27'
            or not isinstance(payload[1], list) or len(payload[1]) != 3 or native.render(payload[1][0]) != '2'):
        raise ValueError('Unsupported DataProcessor tabular attribute layout')
    return payload[1][1], payload[1][2], payload[19]


def string_pattern(pattern):
    return (isinstance(pattern, list) and len(pattern) == 2 and native.render(pattern[0]) == '"Pattern"'
            and isinstance(pattern[1], list) and len(pattern[1]) in (1, 3)
            and native.render(pattern[1][0]) == '"S"')


def project(raw, oid):
    if DESIGN_TIME_REF.encode('ascii') not in raw:
        return None
    text = raw.decode('utf-8-sig')
    docs = native.Parser(text).documents()
    if len(docs) != 1:
        return None
    body = docs[0]
    profile = native_tabular.layout('DataProcessor')
    if not isinstance(body, list) or len(body) <= profile['slot']:
        return None
    _, actual, name = inline_identity(native_form_profiles.owner_common(body, 'DataProcessor'), 'DataProcessor')
    if actual != oid:
        raise ValueError('DataProcessor identity differs from its stored UUID')
    changes, columns, selected = [], {}, set()
    for section in native_tabular.collection(body, 'DataProcessor'):
        _, section_id, section_name = inline_identity(native_tabular.common(section), 'TabularSection')
        if section_id in columns:
            raise ValueError('Ambiguous DataProcessor tabular section')
        attributes = []
        for entry in native_tabular.attributes(section):
            common, pattern, fill = tabular_attribute(entry)
            _, column_id, column_name = inline_identity(common, 'Attribute')
            attributes.append((column_id, column_name))
            if native.render(fill) == EMPTY_REF and string_pattern(pattern):
                changes.append((fill.start, fill.end, '{"U"}'))
                selected.add(column_id)
        columns[section_id] = section_name, attributes
    if not changes:
        return None
    features = [oid, *columns, *(key for _, rows in columns.values() for key, _ in rows)]
    if len(features) != len(set(features)):
        raise ValueError('Ambiguous DataProcessor tabular feature identity')
    return splice(raw, text, changes), (oid, name, columns, selected)


def xml_name(node):
    return node.findtext(Q+'Properties/'+Q+'Name')


def restore_xml(raw, proof):
    oid, name, columns, selected = proof
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    owner = export_coverage.declaration_node(root, oid, 'DataProcessor', name)
    sections = owner.findall(Q+'ChildObjects/'+Q+'TabularSection')
    if [(node.get('uuid'), xml_name(node)) for node in sections] != [
            (key, value[0]) for key, value in columns.items()]:
        raise ValueError('Recovered DataProcessor changed tabular section identities')
    for section in sections:
        attributes = section.findall(Q+'ChildObjects/'+Q+'Attribute')
        if [(node.get('uuid'), xml_name(node)) for node in attributes] != columns[section.get('uuid')][1]:
            raise ValueError('Recovered DataProcessor changed tabular attribute identities')
        for column in attributes:
            if column.get('uuid') not in selected:
                continue
            properties = column.find(Q+'Properties')
            fields = properties.findall(Q+'FillValue')
            types = properties.findall(Q+'Type/{'+xml_namespaces.CORE+'}Type')
            if (len(types) != 1 or qname(types[0].text or '', xml_namespaces.context(scopes, types[0])) != (XSD, 'string')
                    or len(fields) != 1 or len(fields[0]) or (fields[0].text or '').strip()
                    or fields[0].attrib != {XSI+'nil': 'true'}):
                raise ValueError('Projected DataProcessor FillValue was not exported as undefined')
            fill = fields[0]
            fill.attrib.clear()
            fill.set('xmlns:xr', xml_namespaces.READABLE)
            fill.set(XSI+'type', 'xr:DesignTimeRef')
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def assemble_bundle(output, path, declared, proof):
    from crs_tools.exports.export_files import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered DataProcessor output differs from expected path')
    return {path: restore_xml(output_bytes(output, path), proof)}
