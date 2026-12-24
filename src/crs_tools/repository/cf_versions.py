"""Read and assemble the CF version table independently of cache storage."""
import hashlib
import json
import uuid

from crs_tools.formats import cf_records, native_metadata as s
from crs_tools.repository import repository_metadata


SERVICE={'root','version','versions'}


def digest(raw):return hashlib.sha256(raw).hexdigest()


def record_versions(records):
    values={oid:row['local'] for oid,row in records.items()}
    for row in records.values():values.update(row['externals'])
    return values


def _wire_versions(values):
    return {key: repository_metadata.wire_version(repository_metadata.compiler_uuid(value))
            for key, value in values.items()}


def expected_versions(state):
    """Compare native cache entries in the representation used in XML."""
    return _wire_versions(record_versions(state['objects']))


def source_versions(objects):
    """Use the wire representation for revision 6, preserving revision 5 tokens."""
    expected = {}
    for oid, docs in objects.items():
        metadata = docs[0]
        values = {oid: repository_metadata.version_bytes(metadata, 8).hex(),
                  **repository_metadata.stream_versions(metadata)}
        if repository_metadata.revision(metadata) == '6':
            values = _wire_versions(values)
        expected.update(values)
    return expected


def versions(raw):
    docs=s.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1:raise ValueError('Invalid CF versions documents')
    row=docs[0]
    if len(row)<4 or s.val(row[0])!='1' or len(row)!=2+2*int(s.val(row[1])):raise ValueError('Invalid CF versions layout')
    result={}
    for i in range(2,len(row),2):
        name=s.val(row[i])
        if name in result or not row[i].quoted:raise ValueError('Duplicate/invalid CF version entry')
        result[name]=s.guid(s.val(row[i+1]))
    if '' not in result:raise ValueError('Missing CF versions header')
    return result


def validate_inventory(names,service,root,records,*,service_tokens=None):
    """Return checked native versions without reading application data."""
    expected=record_versions(records)
    if set(names)!=set(expected)|SERVICE:raise ValueError('CF inventory differs from repository context')
    v=versions(service['versions'])
    if set(v)!=set(names)|{''} or any(v.get(key)!=repository_metadata.compiler_uuid(value) for key,value in expected.items()):
        raise ValueError('CF versions differ from repository context')
    cf_records.require_root(service['root'], root)
    if service_tokens is not None:
        service_tokens.update({name:v[name] for name in SERVICE|{''}})
    return expected


def version_bytes(values):
    atoms=[s.atom(1),s.atom(len(values))]
    for key in sorted(values):atoms.extend([s.atom(key,True),s.atom(values[key])])
    return s.text_bytes([atoms])


def service_versions(image,records):
    values={name:repository_metadata.compiler_uuid(value) for name,value in record_versions(records).items()}
    for key in ('root','version'):values[key]=str(uuid.uuid5(uuid.NAMESPACE_OID,key+':'+digest(image[key])))
    anchor=digest(json.dumps(values,sort_keys=True).encode())
    values['versions']=str(uuid.uuid5(uuid.NAMESPACE_OID,'versions:'+anchor))
    values['']=str(uuid.uuid5(uuid.NAMESPACE_OID,'header:'+anchor))
    return version_bytes(values)


def updated_record_versions(before, compiled, names, *, compiled_names=None):
    """Update just the compiled records in the bound source version table."""
    result = versions(before)
    compiled_versions = versions(compiled)
    compiled_names = compiled_names or {}
    for name in names:
        compiled_name = compiled_names.get(name, name)
        if compiled_name not in compiled_versions:
            raise ValueError('Compiler omitted a changed record version: ' + name)
        result[name] = compiled_versions[compiled_name]
    return version_bytes(result)
