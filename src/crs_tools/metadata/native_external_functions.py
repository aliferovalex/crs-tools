"""Preserve and verify inline function collections of external data sources."""
import hashlib

from crs_tools.formats import native_metadata as native
from crs_tools.metadata import metadata_structure, native_collections, native_identity, native_streams


def external_function_block(raw, oid, count):
    rule = next(row['native'] for row in metadata_structure.profile('ExternalDataSource')['collections']
                if row['xml_name'] == 'Function')
    slot, = rule['path']
    text = raw.decode('utf-8-sig')
    record, = native.Parser(text).documents()
    native_identity.common_identity(record, oid)
    if (len(record) != 6 or native.val(record[0]) != '1' or native.val(record[1][0]) != '2'
            or native.val(record[2]) != '3'):
        raise ValueError('Unsupported native external data source layout')
    node = record[slot]
    if (not isinstance(node, list) or len(node) != count + 2
            or [native.val(value) for value in node[:2]] != [rule['collection_id'], str(count)]):
        raise ValueError('External data source function block differs from the verified declaration')
    return text, node


def external_function_bytes(raw, oid, functions):
    text, block = external_function_block(raw, oid, len(functions))
    for (identity, name), entry in zip(functions, block[2:]):
        native_identity.common_identity(entry, identity, name)
    return text[block.start:block.end]


def external_function_proof(preserved, functions):
    return dict(count=len(functions), sha256=hashlib.sha256(preserved.encode('utf-8')).hexdigest())


def describe_external_functions(raw, oid, functions, *, rebind=()):
    preserved = external_function_bytes(raw, oid, functions)
    if rebind and native_identity.atoms(native.Parser(preserved).documents()) & rebind:
        return None
    return dict(members=functions, **external_function_proof(preserved, functions))


def external_function_signature(row):
    return dict(count=row['count'], sha256=row['sha256'])


def verify_external_descriptor(oid, row, descriptor):
    if not {identity for identity, _ in row['members']} <= native_streams.identities(descriptor):
        raise ValueError('External data source functions are absent from its native descriptor: ' + oid)


def verify_external_functions(raw, oid, functions, proof):
    if external_function_proof(external_function_bytes(raw, oid, functions), functions) != proof:
        raise ValueError('External data source function block differs from its verified source bytes')


def read_external_function_donor(donor, root, platform, members):
    """Bind the compiled function collections to their registered native owners."""
    from crs_tools.formats import cf_records
    from crs_tools.metadata import metadata_identifiers

    bodies = cf_records.read_records(donor, members.keys() | {'root',root})
    cf_records.require_resource_root(bodies['root'],root)
    cls = metadata_identifiers.class_id('ExternalDataSource')
    _, registrations, _ = native_collections.groups(bodies[root],root,'Configuration',platform,{cls})
    if not members.keys() <= set(registrations.get(cls,())):
        raise ValueError('resource_cf did not register a selected external data source')
    for oid, functions in members.items():
        external_function_bytes(bodies[oid],oid,functions)
    return {oid:bodies[oid] for oid in members}


def preserve_external_functions(source, compiled, oid, functions):
    """Copy a verified inline collection into an independently compiled body."""
    preserved = external_function_bytes(source, oid, functions)
    return install_external_functions(compiled, oid, functions, preserved)


def install_external_functions(compiled, oid, functions, preserved):
    """Install a verified function collection into the stock owner body."""
    after, empty = external_function_block(compiled, oid, 0)
    result = native.splice(compiled, after, [(empty.start, empty.end, preserved)])
    proof = external_function_proof(preserved, functions)
    verify_external_functions(result, oid, functions, proof)
    return result, proof
