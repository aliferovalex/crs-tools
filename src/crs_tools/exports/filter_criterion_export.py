"""Recover FilterCriterion type sets from registered DefinedType records."""

from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_type_set_export
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import xml_namespaces


Q = export_coverage.Q
DIAGNOSTICS = (
    'metadata_source.filtercriterion.invariant.filter_criterion_resolver: invalid_reference, pattern item',
    'metadata_source.filtercriterion.unresolved.filter_criterion_resolver: missing_reference, pattern item',
)


def record_pattern(raw, oid):
    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    owner = native_object_reader.filter_criterion_fields(documents, oid)
    if owner is None:
        return None
    _, common, pattern = owner[5]
    if not isinstance(pattern, list) or not pattern or native.render(pattern[0]) != '"Pattern"':
        return None
    return text, native_type_set_export.name_of(common, oid), pattern


def requested_types(raw, oid):
    parsed = record_pattern(raw, oid)
    if parsed is None:
        return set()
    return {value for member in parsed[2][1:] if (value := native_type_set_export.reference(member)) is not None}


def project(raw, oid, known_types):
    parsed = record_pattern(raw, oid)
    if parsed is None:
        return None
    text, name, pattern = parsed
    kept, removed = native_type_set_export.split_alternatives(pattern, known_types)
    if not removed:
        return None
    replacement = native.render([pattern[0], *kept])
    return splice(raw, text, [(pattern.start, pattern.end, replacement)]), (oid, name, len(kept), removed)


def assemble_bundle(output, path, declared, proof):
    from crs_tools.exports.export_files import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered criterion declaration differs from expected path')
    text = output_bytes(output, path).decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    oid, name, kept, removed = proof
    owner = export_coverage.declaration_node(root, oid, 'FilterCriterion', name)
    fields = owner.findall(Q+'Properties/'+Q+'Type')
    if len(fields) != 1:
        raise ValueError('Missing projected filter criterion type')
    native_type_set_export.restore_alternatives(fields[0], kept, removed)
    return {path: xml_namespaces.render(root, text, scopes).encode('utf-8')}
