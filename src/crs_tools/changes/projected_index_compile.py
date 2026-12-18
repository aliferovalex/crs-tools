"""Compile whole additional index files via verified owner projections."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_OID, uuid4, uuid5
from xml.etree import ElementTree as ET

from crs_tools.changes.bootstrap_ancestors import root_context_inputs
from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import metadata_structure
from crs_tools.formats import cf_records
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.exports import projected_index_export
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.repository import cf_versions
from crs_tools.changes import role_rights_members
from crs_tools.changes import xml_compare


REGISTER_SURROGATE = 'AccumulationRegister'
REGISTER_OWNERS = frozenset(('InformationRegister', 'AccumulationRegister', 'AccountingRegister', 'CalculationRegister', 'Sequence'))
# Names accepted by the stock encoder for each native selector code.
ENCODER_FIELDS = {
    REGISTER_SURROGATE: {-2:'Period', -3:'Recorder', -4:'LineNumber', -5:'Ref'},
    'Catalog': {-2:'Code', -3:'Description', -4:'Parent', -5:'Owner', -6:'IsFolder', -7:'DeletionMark',
                -8:'Ref', -10:'Predefined', -13:'PredefinedDataName'},
}


def surrogate_kind(owner):
    return REGISTER_SURROGATE if owner in REGISTER_OWNERS else 'Catalog'


def available_standard_fields(route, raw):
    q = MD
    xml_compare.file_document(route['definition'], raw)
    document = ET.fromstring(raw)
    kind = route['kind']
    if (document.tag != q + 'MetaDataObject' or len(document) != 1
            or document[0].tag != q + kind or document[0].get('uuid') != route['owner_id']):
        raise ValueError('AdditionalIndexes definition differs from its owner: ' + route['definition'])
    props = document[0].find(q + 'Properties')
    if props is None or props.findtext(q + 'Name') != route['name']:
        raise ValueError('AdditionalIndexes definition has a different owner name: ' + route['definition'])
    fields = {name: code for code, name in projected_index_export.STANDARD_FIELDS[kind].items()}
    if kind == 'InformationRegister':
        if props.findtext(q + 'InformationRegisterPeriodicity', 'Nonperiodical') == 'Nonperiodical':
            fields.pop('Period')
        if props.findtext(q + 'WriteMode') != 'RecorderSubordinate':
            for name in ('Recorder', 'LineNumber', 'Active'):
                fields.pop(name)
    if kind == 'Catalog':
        if props.findtext(q+'Hierarchical') == 'false':
            fields.pop('Parent')
            fields.pop('IsFolder')
        if not props.findall(q+'Owners/*'):
            fields.pop('Owner')
    return fields


def projection(route, owner, raw, owner_xml, name, layout, version):
    path = route['path']
    xml_compare.file_document(path, raw)
    ns = '{' + projected_index_export.NAMESPACE + '}'
    indexes = ET.fromstring(raw)
    if indexes.tag != ns + 'AdditionalIndexes':
        raise ValueError('Invalid AdditionalIndexes document: ' + path)
    owner_standard = available_standard_fields(route, owner_xml)
    surrogate = surrogate_kind(route['kind'])
    entries = indexes.findall(ns + 'AdditionalIndex')
    prefix = route['kind'] + '.' + route['name'] + '.'
    include_tabular = any(index.findtext(ns+'Table', '').startswith(prefix) for index in entries)
    tables = projected_index_export.index_tables(route, owner, include_tabular=include_tabular)
    by_label = {table.label:(table, {field:identity for identity, field in table.fields.items()})
                for table in tables.values()}
    used = {}
    projected = {}
    identities = tables.keys() | {identity for table in tables.values() for identity in table.fields}
    for index in entries:
        selector = index.find(ns + 'Table')
        selected = by_label.get(selector.text) if selector is not None else None
        if selected is None:
            raise ValueError('AdditionalIndexes table differs from its owner: ' + path)
        table, named = selected
        if len(named) != len(table.fields):
            raise ValueError('Ambiguous additional index owner field in ' + table.label)
        selector.text = surrogate + '.' + name
        standard_fields, aliases = owner_standard, ENCODER_FIELDS[surrogate]
        parent = []
        if table.section is not None:
            selector.text += '.' + table.section['name']
            standard_fields = {field:code for code, field in table.standard.items()}
            aliases = ENCODER_FIELDS[REGISTER_SURROGATE]
            parent = [table.section]
            used.setdefault(table.identity, parent)
        for field in index.findall(ns + 'IndexedFields/' + ns + 'Field') + index.findall(ns + 'AdditionalFields/' + ns + 'Field'):
            value = field.text
            if value in standard_fields:
                if value in named:
                    raise ValueError('Ambiguous additional index field: ' + value)
                code = standard_fields[value]
                if code in aliases:
                    field.text = aliases[code]
                    continue
                identity = str(uuid5(NAMESPACE_OID, table.identity + '/index-selector/' + str(code)))
                if identity in identities:
                    raise ValueError('Projected index field identity collides with its owner: ' + identity)
                projected[identity] = code
            elif value in named:
                identity = named[value]
            else:
                raise ValueError('AdditionalIndexes field is unavailable in the target ' + table.label + ': ' + str(value))
            if identity not in used:
                used[identity] = parent + [dict(kind='Attribute', id=identity, name='IndexField' + str(len(used) + 1))]
            field.text = used[identity][-1]['name']

    q = MD
    xr = compiled_graph.XR
    oid = route['owner_id']
    metadata = ET.Element(q + 'MetaDataObject', version=version)
    node = ET.SubElement(metadata, q + surrogate, uuid=oid)
    internal = ET.SubElement(node, q + 'InternalInfo')
    for category in native_object_profiles.reference_types(surrogate).values():
        generated = ET.SubElement(internal, xr + 'GeneratedType',
                                   name=native_object_profiles.generated_name(surrogate, category, name), category=category)
        for field in ('TypeId', 'ValueId'):
            ET.SubElement(generated, xr + field).text = str(uuid5(NAMESPACE_OID, oid + '/' + category + '/' + field))
    properties = ET.SubElement(node, q + 'Properties')
    ET.SubElement(properties, q + 'Name').text = name
    for prop, value in layout['defaults'].items():
        ET.SubElement(properties, q + prop).text = value
    role_rights_members.write_members(node, surrogate, name, used.values(), layout)
    return ET.tostring(metadata, encoding='utf-8'), ET.tostring(indexes, encoding='utf-8'), projected


def compile_streams(compiler, platform, root, read_bodies, routes, files):
    """Return original-owner streams, after verifying the compiler's complete inverse."""
    bodies = read_bodies({root} | {route['owner_id'] for route in routes.values()})
    _, inputs = root_context_inputs(
        dict(root_id=root, objects={root: {}}), bodies[root], platform, {}, with_dependencies=False)
    configuration = ET.fromstring(inputs['Configuration.xml'])
    q = MD
    children = configuration[0].find(q + 'ChildObjects')
    result_keys, projections = {}, {}
    for key, route in routes.items():
        oid = route['owner_id']
        surrogate = surrogate_kind(route['kind'])
        layout = native_object_profiles.layout(surrogate, platform)
        suffix, = (suffix for suffix, row in native_streams.routes(surrogate).items() if row['codec'] == 'AdditionalIndexes')
        name = 'CRSIndex' + oid.replace('-', '')
        ET.SubElement(children, q + surrogate).text = name
        metadata, indexes, projections[key] = projection(
            route, bodies[oid], files[route['path']], files[route['definition']], name, layout, configuration.get('version'))
        base = metadata_structure.folder(surrogate) + '/' + name
        inputs[base + '.xml'] = metadata
        inputs[base + '/Ext/AdditionalIndexes.xml'] = indexes
        result_keys[key] = oid + suffix
    inputs['Configuration.xml'] = ET.tostring(configuration, encoding='utf-8')
    with TemporaryDirectory(prefix='projected-indexes-', dir=compiler.work) as temporary:
        source = Path(temporary) / 'source'
        output = Path(temporary) / 'indexes.cf'
        write_bootstrap_source(source, inputs)
        compiler.execute('cf', 'bootstrap', source, output, '--platform', platform, '--base-free')
        compiled = cf_records.read_records(output, {'versions'} | set(result_keys.values()))
    versions = cf_versions.versions(compiled['versions'])
    streams, final_versions = {}, {}
    for key, route in routes.items():
        alias = result_keys[key]
        raw = compiled[alias]
        version = versions[alias]
        if projections[key]:
            raw = native_resource_references.project_additional_index_selectors(raw, projections[key])
            version = str(uuid4())
        projected_index_export.verify_target(route, bodies[route['owner_id']], raw, files[route['path']], label='Compiled')
        streams[key] = raw
        final_versions[key] = version
    return streams, final_versions
