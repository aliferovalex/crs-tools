"""Read indexed streams from a native complete-version storage (duplicates allowed)."""
import base64,hashlib,struct,uuid
from collections.abc import Mapping
from crs_tools.formats import native_metadata as s
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits
from crs_tools.formats.native_storage_file import FileStorage

# A complete configuration contains many individually bounded records.
MAX_STORAGE_BYTES = s.MAX_STORAGE_BYTES


class MemoryRecords(Mapping):
    """Keep one immutable buffer and materialize only requested records."""
    def __init__(self,data,offsets):
        self.data=data
        self.offsets=offsets

    def __getitem__(self,key):
        start,end=self.offsets[key]
        return self.data[start:end]

    def __iter__(self):return iter(self.offsets)
    def __len__(self):return len(self.offsets)
    def __contains__(self,key):return key in self.offsets


def records(data):
    if isinstance(data,FileStorage):return data,data.manifest
    if len(data)<128 or len(data)>limits.get('storage_bytes',MAX_STORAGE_BYTES) or data[:8]!=s.HEADER[:8]:raise ValueError('Unsupported version storage: bytes='+str(len(data)))
    data=bytes(data);view=memoryview(data)
    if data[-36:-20]!=s.EOF_MARKER or hashlib.sha1(view[:-20]).digest()!=data[-20:]:raise ValueError('Version storage checksum mismatch')
    count=struct.unpack_from('<I',data,8)[0];start=len(data)-struct.unpack_from('<Q',data,len(data)-64)[0]
    if not 12<=start<len(data)-64:raise ValueError('Invalid version index offset')
    index,end=s.read_record(data,start)
    if end!=len(data)-64 or index[:12]!=bytes.fromhex('11223344')+struct.pack('<II',2,count) or len(index)!=52+28*count:raise ValueError('Invalid version index')
    if index[-40:-20]!=bytes(20) or hashlib.sha1(index[:-20]).digest()!=index[-20:]:raise ValueError('Version index checksum mismatch')
    spans={};offsets={};pos=12
    while pos<start:
        offset=pos;payload,pos=s.read_record(view,pos)
        if pos>start:raise ValueError('Record overlaps version index')
        digest=hashlib.sha1(payload).digest();offsets[offset]=digest;spans[digest.hex()]=(offset+8,pos)
    entries={};previous=None
    for pos in range(12,len(index)-40,28):
        digest=index[pos:pos+20];offset=struct.unpack_from('<Q',index,pos+20)[0]
        if (previous is not None and digest<previous) or offset in entries:raise ValueError('Unsorted or duplicate version index entry')
        entries[offset]=digest;previous=digest
    key=data[-56:-36].hex()
    if entries!=offsets or len(entries)!=count or key not in spans:raise ValueError('Version index does not match records')
    payloads=MemoryRecords(data,spans)
    return payloads,s.Parser(payloads[key].decode('utf-8-sig')).documents()[0]


def manifest_entries(payloads,manifest):
    """Validate every manifest link before it is indexed."""
    if len(manifest)<2 or s.val(manifest[0])!='0':raise ValueError('Unsupported version manifest')
    pos=2;seen=set();object_count=int(s.val(manifest[1]))
    if object_count<0:raise ValueError('Invalid version manifest object count')
    for _ in range(object_count):
        if pos+4>len(manifest):raise ValueError('Invalid version object manifest')
        object_id=str(uuid.UUID(s.val(manifest[pos])));meta_hash=s.val(manifest[pos+1]);body_hash=s.val(manifest[pos+2]);count=int(s.val(manifest[pos+3]));pos+=4
        if (object_id in seen or count<0 or count>1024 or pos+count*2>len(manifest)
                or meta_hash not in payloads or body_hash not in payloads):raise ValueError('Invalid version object manifest')
        seen.add(object_id);streams={}
        for _ in range(count):
            name=s.val(manifest[pos]);digest=s.val(manifest[pos+1]);pos+=2
            if name in streams or digest not in payloads:raise ValueError('Invalid external manifest')
            streams[name]=digest
        yield object_id,meta_hash,body_hash,streams
    if pos!=len(manifest):raise ValueError('Object missing or malformed version manifest')


class VersionIndex:
    """Reuse the verified container and manifest for lookups in one operation."""
    def __init__(self,data,*,manifest=None):
        self.payloads,manifest=records(data) if manifest is None else (data,manifest)
        self.entries={row[0]:(position,row) for position,row in enumerate(manifest_entries(self.payloads,manifest))}

    def select(self,wanted):
        if wanted is not None and wanted-self.entries.keys():raise ValueError('Object missing or malformed version manifest')
        rows=self.entries.values()
        if wanted is not None and len(wanted)<len(self.entries):
            rows=sorted((self.entries[oid] for oid in wanted),key=lambda item:item[0])
        return (row for _,row in rows)

    def stream_records(self, object_id):
        """Read a manifest object's compressed streams one at a time."""
        _, (_, _, _, streams) = self.entries[object_id]
        for name, digest in streams.items():
            yield name, self.payloads[digest]


def version_index(data):
    """Reuse a verified index when combining readers within one operation."""
    return data if data is None or isinstance(data,VersionIndex) else VersionIndex(data)


def iter_native(data,object_ids=None,*,partial_externals=False,stream_filter=None):
    """Snapshots may intentionally carry only explicitly requested streams."""
    wanted=None if object_ids is None else {str(uuid.UUID(oid)) for oid in object_ids}
    if isinstance(data,VersionIndex):
        payloads=data.payloads;rows=data.select(wanted)
    else:
        payloads,manifest=records(data);rows=manifest_entries(payloads,manifest)
    found=set()
    for object_id,meta_hash,body_hash,streams in rows:
        if wanted is not None and object_id not in wanted:continue
        docs=repository_metadata.documents(payloads[meta_hash],object_id)
        versions=repository_metadata.stream_versions(docs[0])
        matching=streams.keys()<=versions.keys() if partial_externals else streams.keys()==versions.keys()
        if not matching:
            raise ValueError('External versions/manifest mismatch')
        found.add(object_id)
        yield object_id,docs,payloads[body_hash],{name:payloads[digest] for name,digest in streams.items()
                                               if stream_filter is None or stream_filter(object_id,name)}
    if wanted is not None and found!=wanted:raise ValueError('Object missing or malformed version manifest')


def extract_many(data,object_ids=None,*,partial_externals=False):
    found={}
    for oid,docs,body,streams in iter_native(data,object_ids,partial_externals=partial_externals):
        m=docs[0]
        versions=repository_metadata.stream_versions(m)
        found[oid]=dict(data=base64.b64encode(body).decode(),object_id=oid,class_id=s.val(m[2]),parent_id=s.val(m[3]),version_number=int(s.val(m[5])),
                        original=repository_metadata.exposed_version(m,7),local=repository_metadata.exposed_version(m,8),
                       externals=[dict(name=name,version=versions[name],data=base64.b64encode(blob).decode()) for name,blob in streams.items()])
    return found


def extract(data,oid):
    oid=str(uuid.UUID(oid))
    return extract_many(data,{oid})[oid]


def storage(request,error='Invalid version storage'):
    """File and base64 inputs have the same checked record interface."""
    cached=request.get('_version_index')
    if isinstance(cached,VersionIndex):return cached
    if 'storage_file' in request:
        cached=request.get('_storage_file_reader')
        if cached is None:
            cached=FileStorage(request['storage_file']);request['_storage_file_reader']=cached
        return cached
    return s.decode_storage(request['storage'],error)


def from_request(request):
    return extract(storage(request,'Oversized version input'),request['object_id'])
