"""Decode incoming repository metadata and its two version encodings."""
import base64
import re
import uuid
from xml.etree import ElementTree as ET

from crs_tools.formats import native_metadata as native
from crs_tools.runtime import resource_limits as limits


HEADER_PREFIXES=(b'\xef\xbb\xbf{5,',b'\xef\xbb\xbf{6,')
PACKED_VERSION=re.compile('[0-9a-f]{40}')


def compiler_uuid(version):
    """Use a deterministic CF version UUID for a complete packed token."""
    if PACKED_VERSION.fullmatch(version):
        return str(uuid.uuid5(uuid.NAMESPACE_OID,'crs-fragment:'+version))
    return str(uuid.UUID(version))


def wire_version(version):
    """Encode a stored native version without truncating revision 6 tokens."""
    if PACKED_VERSION.fullmatch(version):
        return version
    return uuid.UUID(version).bytes_le.hex()+'00000000'


def cached_version(version, *, packed):
    """Store a verified wire token in the cache's source revision scheme."""
    if not isinstance(version,str) or not PACKED_VERSION.fullmatch(version):
        raise ValueError('Invalid native cache version')
    return version if packed else str(uuid.UUID(bytes_le=bytes.fromhex(version[:32])))


def matches_cached_version(current, requested):
    # Removal manifests canonicalize UUID-shaped tokens before binding the owner.
    return current is not None and (current==requested or (PACKED_VERSION.fullmatch(current) is not None
                                                          and current==wire_version(requested)))


def source_revision_fields(headers):
    return {'source_metadata_revision':6} if {revision(header) for header in headers}=={'6'} else {}


def revision(metadata):
    if not isinstance(metadata,list) or len(metadata)!=17:
        raise ValueError('Unsupported repository metadata shape')
    marker=metadata[0]
    if not isinstance(marker,native.Atom) or marker.quoted or marker.value not in ('5','6'):
        raise ValueError('Unsupported repository metadata revision')
    return marker.value


def documents(raw, object_id=None):
    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=3:
        raise ValueError('Unsupported repository metadata documents')
    metadata=docs[0]
    marker=revision(metadata)
    if object_id is not None and native.val(metadata[1])!=object_id:
        raise ValueError('Repository metadata object differs from manifest')
    if marker=='6':
        version_token(marker,metadata[7])
        version_token(marker,metadata[8])
    return docs


def version_token(marker, value):
    text=native.val(value)
    if marker=='5':
        return uuid.UUID(text).bytes_le+bytes(4)
    if marker!='6' or value.quoted or len(text)!=28:
        raise ValueError('Invalid native repository version token')
    token=base64.b64decode(text,validate=True)
    if len(token)!=20:
        raise ValueError('Invalid native repository version width')
    return token


def version_bytes(metadata, index):
    return version_token(revision(metadata),metadata[index])


def exposed_version(metadata,index):
    marker=revision(metadata)
    width=16 if marker=='5' else 20
    return version_token(marker,metadata[index])[:width].hex()


def matches_version(metadata, index, advertised):
    if not isinstance(advertised,str) or not re.fullmatch(r'[0-9a-fA-F]{40}',advertised):
        return False
    expected=version_bytes(metadata,index)
    actual=bytes.fromhex(advertised)
    return expected==actual if revision(metadata)=='6' else expected[:16]==actual[:16]


def stream_values(group):
    if (not isinstance(group,list) or not group or not isinstance(group[0],native.Atom)
            or not group[0].value.isdecimal() or len(group)!=1+2*int(group[0].value)):
        raise ValueError('Invalid external version map')
    seen=set()
    for name,value in zip(group[1::2],group[2::2]):
        if not isinstance(name,native.Atom) or not isinstance(value,native.Atom) or not name.value or name.value in seen:
            raise ValueError('Invalid or duplicate external stream')
        seen.add(name.value)
        yield name.value,value


def stream_versions(metadata):
    marker=revision(metadata)
    return {name:version_token(marker,value).hex() for name,value in stream_values(metadata[11])}


def cached_stream_versions(metadata):
    packed=revision(metadata)=='6'
    return {name:cached_version(version,packed=packed) for name,version in stream_versions(metadata).items()}


def depot_identifiers(text, *, include_root=True):
    if len(text)>limits.get('record_bytes') or '<!DOCTYPE' in text.upper():raise ValueError('Invalid repository information')
    root=ET.fromstring(text);q='{'+native.NS+'}'
    for node in root.iter():
        if node.tag in (q+'exc',q+'exception') and (node.text or '').strip():raise ValueError('Repository information failed')
    prefix=q+'info/'+q+'info/'+q
    depot=root.findall(prefix+'depotID')
    roots=root.findall(prefix+'rootID') if include_root else []
    if not depot:raise ValueError('Missing repository identity')
    if len(depot)!=1 or len(roots)>1:raise ValueError('Ambiguous repository identity')
    return (native.guid(depot[0].get('value','')),
            native.guid(roots[0].get('value','')) if roots else None)


def identity(request):
    if 'repository_info' in request:
        return depot_identifiers(request['repository_info'],include_root=False)[0]
    return native.guid(request['repository_id'])
