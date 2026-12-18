"""Read the configuration's Version for commit history, never from history labels."""
import base64
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import zlib
import uuid
from crs_tools.repository import external_data
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.formats import native_metadata as s
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.runtime import resource_limits as limits


BLOCK_SIZE = 1024 * 1024


def from_body(body,object_id,platform):
    docs=s.Parser(body.decode('utf-8-sig')).documents()
    return reader.configuration_version(docs,object_id,platform)


def _inflated_packet(source):
    budget = limits.get('packet_bytes', file_backed=True)
    if source.read(len(s.SERIALIZER)) != s.SERIALIZER:
        raise ValueError('Invalid commit packet header')
    if budget is not None and os.fstat(source.fileno()).st_size > budget:
        raise ValueError('Oversized commit packet')
    decoder = zlib.decompressobj(-15)
    compressed = len(s.SERIALIZER)
    try:
        for data in iter(lambda: source.read(BLOCK_SIZE), b''):
            compressed += len(data)
            if budget is not None and compressed > budget:
                raise ValueError('Oversized commit packet')
            while data:
                block = decoder.decompress(data, BLOCK_SIZE)
                if decoder.unused_data:
                    raise ValueError('Trailing compressed commit packet data')
                if block:
                    yield block
                data = decoder.unconsumed_tail
    except zlib.error as error:
        raise ValueError('Invalid compressed commit packet') from error
    if not decoder.eof:
        raise ValueError('Truncated compressed commit packet')


def _extract_packet_storage(source, output, *, include_graph=False):
    chunks = _inflated_packet(source)
    pending = memoryview(b'')

    def transfer(size, write):
        nonlocal pending
        while size:
            if not pending:
                pending = memoryview(next(chunks, b''))
                if not pending:
                    raise ValueError('Truncated commit packet data')
            count = min(size, len(pending))
            if write is not None:
                write(pending[:count])
            pending = pending[count:]
            size -= count

    def header(size):
        result = bytearray()
        transfer(size, result.extend)
        return result

    graph_size, = struct.unpack('<Q', header(8))
    if graph_size > limits.get('record_bytes'):
        raise ValueError('Invalid commit graph record size')
    graph = None
    if include_graph:
        graph = header(graph_size)
    else:
        transfer(graph_size, None)
    if header(4) != bytes(4):
        raise ValueError('Invalid commit graph separator')
    storage_size, = struct.unpack('<Q', header(8))
    budget = limits.get('storage_bytes', file_backed=True)
    if storage_size < 128 or budget is not None and storage_size > budget:
        raise ValueError('Invalid commit storage size')
    space = limits.OutputSpace(output.parent, purpose='commit storage')
    space.require(storage_size)
    with output.open('xb') as destination:
        def write(block):
            space.consume(len(block))
            destination.write(block)

        transfer(storage_size, write)
        if pending or next(chunks, None) is not None:
            raise ValueError('Trailing commit packet data')
    return graph


def from_packet_file(path, object_id, platform, work_directory):
    with Path(path).open('rb') as source, TemporaryDirectory(prefix='crs-version-', dir=work_directory) as work:
        storage = Path(work) / 'storage.bin'
        _extract_packet_storage(source, storage)
        return from_storage(FileStorage(storage), object_id, platform)


def read(request):
    oid=request['object_id'];mode=request['mode']
    if mode not in ('snapshot','packet'):raise ValueError('Unknown configuration version source')
    if mode=='snapshot':storage=s.decode_storage(request['data'])
    else:
        budget=limits.get('packet_bytes')
        encoded=request['data']
        if not isinstance(encoded,str) or len(encoded)>4*((budget+2)//3):raise ValueError('Oversized commit packet')
        data=base64.b64decode(encoded,validate=True)
        if len(data)>budget or not data.startswith(s.SERIALIZER):raise ValueError('Invalid commit packet header')
        decoder=zlib.decompressobj(-15);raw=decoder.decompress(data[len(s.SERIALIZER):],budget+1)
        if len(raw)>budget or not decoder.eof or decoder.unused_data:raise ValueError('Invalid or oversized commit packet')
        _,pos=s.read_record(raw,0)
        if raw[pos:pos+4]!=bytes(4):raise ValueError('Invalid commit graph separator')
        storage,end=s.read_record(raw,pos+4,budget=limits.get('storage_bytes'))
        if end!=len(raw):raise ValueError('Trailing commit packet data')
    return dict(version_code=from_storage(storage,oid,request['platform'],
                                         snapshot=request if mode=='snapshot' else None),object_id=oid)


def from_storage(storage, oid, platform, *, snapshot=None):
    payloads,manifest=external_data.records(storage)
    if len(manifest)<2 or s.val(manifest[0])!='0':raise ValueError('Invalid configuration version manifest')
    pos=2;found=None;seen=set()
    count=int(s.val(manifest[1]))
    if count<0:raise ValueError('Invalid configuration version manifest')
    for _ in range(count):
        if pos+4>len(manifest):raise ValueError('Invalid configuration version manifest')
        identity=s.val(manifest[pos]);meta_hash=s.val(manifest[pos+1]);body_hash=s.val(manifest[pos+2])
        count=int(s.val(manifest[pos+3]));pos+=4
        if identity in seen or count<0 or pos+count*2>len(manifest):raise ValueError('Invalid configuration version manifest')
        seen.add(identity);pos+=count*2
        if identity!=oid:continue
        docs=s.Parser(payloads[meta_hash].decode('utf-8-sig')).documents();m=docs[0]
        if (len(m)!=17 or s.val(m[0])!=('5' if snapshot is not None else '6') or s.val(m[1])!=oid
                or s.val(m[2])!=metadata_identifiers.class_id('Configuration') or s.val(m[3])!=s.ZERO):
            raise ValueError('Configuration version source is not the repository root')
        if snapshot is not None:
            for name,index in (('original',7),('local',8)):
                if snapshot[name][:32]!=uuid.UUID(s.val(m[index])).bytes_le.hex():
                    raise ValueError('Configuration version snapshot differs from root descriptor')
        found=from_body(s.inflate(payloads[body_hash]),oid,platform)
    if pos!=len(manifest) or found is None:raise ValueError('Configuration root is absent from version source')
    return found
