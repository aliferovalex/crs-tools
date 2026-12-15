"""Local measurement only. Run with CRS serialization modules on PYTHONPATH."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import io
import json
import mmap
import os
from pathlib import Path
import shutil
import sqlite3
import statistics
import struct
import time

import cf_container as container
import cf_records
import native_metadata as native
import repository_cache as cache
import workspace_index

CHUNK = 1024 * 1024
clock = time.perf_counter


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


@contextmanager
def catalog(path):
    with path.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as src:
        base = cf_records.primary_container_offset(src)
        cf = container.detect_format(src, base)
        cf.read(src, base, index_only=True)
        yield src, cf


def source_parts(src, cf, key):
    return container.MemberData(cf, src, cf.files[key][1])


def checked(parts, expected):
    sha = hashlib.sha256()
    size = 0
    for part in parts:
        size += len(part)
        sha.update(part)
        yield part
    require(size == expected['bytes'] and sha.hexdigest() == expected['sha256'],
            'Packed record integrity failure')


def connect(path, *, transaction=True):
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)
    db.execute('PRAGMA trusted_schema=OFF')
    if transaction:
        db.execute('BEGIN')
    return db


def ingest(source, path, state):
    before = clock()
    require(digest(source) == state['cf_sha256'], 'Wrong source CF')
    result = dict(source_hash_seconds=clock()-before, cf_bytes=source.stat().st_size)
    expected = state['packed_entries']
    require(expected.keys() == state['entries'].keys(), 'Unbound packed entries')
    start = clock()
    with catalog(source) as (src,cf), closing(sqlite3.connect(path)) as db, db:
        require(cf.files.keys() == expected.keys(), 'Unexpected CF records')
        result.update(catalog_seconds=clock()-start, sqlite=sqlite3.sqlite_version,
                      blob_limit=db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH))
        db.executescript("""
            PRAGMA page_size=4096;
            BEGIN;
            CREATE TABLE snapshot(sha TEXT, prefix BLOB, wide INT, block_size INT);
            CREATE TABLE records(name TEXT UNIQUE, attr BLOB, first_block INTEGER);
            CREATE TABLE blobs(first_block INTEGER PRIMARY KEY, digest BLOB UNIQUE, size INTEGER, blocks INTEGER);
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, payload BLOB NOT NULL);
        """)
        db.execute('INSERT INTO snapshot VALUES (?,?,?,?)',
                   (state['cf_sha256'],src[:cf.offset],int(isinstance(cf,container.Container64)),cf.default_block_size))
        toc = container.Document(cf).read(src,cf.header_size,cf.index_block_size)
        pointers = struct.iter_unpack('<3'+cf.index_fmt,toc)
        known = {}
        counter = 1
        for num, (key,(header,offset,_)) in enumerate(zip(cf.files,pointers,strict=True),1):
            attr = container.Document(cf).read(src,header)
            require(offset == cf.files[key][1] and attr[20:].decode('utf-16-le').split('\0')[0]==key,
                    'Header disagrees with catalog')
            info = expected[key]
            token = bytes.fromhex(info['sha256'])
            fresh = token not in known
            first = known.setdefault(token,counter)
            for block in checked(source_parts(src,cf,key),info):
                if fresh:
                    for part in range(0,len(block),CHUNK):
                        db.execute('INSERT INTO chunks VALUES (?,?)',(counter,block[part:part+CHUNK]))
                        counter += 1
            if fresh:
                db.execute('INSERT INTO blobs VALUES (?,?,?,?)',(first,token,info['bytes'],counter-first))
            db.execute('INSERT INTO records VALUES (?,?,?)',(key,attr,first))
            if num%25000==0:
                print('ingest',num,round(clock()-start,2),flush=True)
        result.update(records=num, unique=len(known), blocks=counter-1,
                      packed_bytes=sum(row['bytes'] for row in expected.values()),
                      max_packed=max(row['bytes'] for row in expected.values()),
                      max_blocks=db.execute('SELECT max(blocks) FROM blobs').fetchone()[0],
                      unique_bytes=db.execute('SELECT sum(size) FROM blobs').fetchone()[0])
    result.update(import_seconds=clock()-start,sqlite_bytes=path.stat().st_size)
    return result


def blocks(db, first, count):
    for (payload,) in db.execute('SELECT payload FROM chunks WHERE id>=? AND id<? ORDER BY id',
                                 (first,first+count)):
        yield payload


def packed(db, key, info):
    row=db.execute('SELECT b.first_block,b.blocks,b.size,b.digest FROM records r '
                   'JOIN blobs b USING(first_block) WHERE r.name=?',(key,)).fetchone()
    require(row is not None, 'Missing record')
    first,count,size,sha=row
    require(sha.hex()==info['sha256'] and size==info['bytes'], 'Incorrect blob binding')
    return checked(blocks(db,first,count),info)


def restore(db, target, state):
    expected=state['packed_entries']
    sha,prefix,wide,block=db.execute('SELECT * FROM snapshot').fetchone()
    require(sha==state['cf_sha256'], 'Different source generation')
    require(prefix==(cf_records.format16_preamble() if wide else b''), 'Unexpected service prefix')
    require(0<block<=65536 and not block & (block-1),'Invalid default block')
    start=clock()
    with target.open('xb') as f:
        f.write(prefix)
        writer=(container.Container64 if wide else container.Container)()
        writer.file=cf_records._OffsetWriter(f,len(prefix)) if prefix else f
        writer.default_block_size=block
        writer.write_header(len(expected))
        missing=set(expected)
        for key,attr in db.execute('SELECT name,attr FROM records ORDER BY rowid'):
            missing.remove(key)
            require(attr[20:].decode('utf-16-le').split('\0')[0]==key, 'Record header mismatch')
            header=container.Document(writer).write(io.BytesIO(attr))
            info=expected[key]
            size=info['bytes']
            offset=container.Document(writer).write_chunks(packed(db,key,info),size,doc_size=size,
                                                           min_block_size=block)
            writer.toc.append((header,offset))
        require(not missing,'Incomplete snapshot')
        writer.write_table_off_content()
        f.flush()
        os.fsync(f.fileno())
    return dict(restore_seconds=clock()-start,restored_bytes=target.stat().st_size)


def verify(target,state):
    start=clock()
    sha=digest(target)
    result=dict(byte_identical=sha==state['cf_sha256'],restored_sha256=sha,hash_seconds=clock()-start)
    print(result,flush=True)
    total=0
    with catalog(target) as (src,cf):
        require(cf.files.keys()==state['entries'].keys(),'Unexpected output catalog')
        for num,key in enumerate(cf.files,1):
            decoded=hashlib.sha256()
            parts=checked(source_parts(src,cf,key),state['packed_entries'][key])
            for block in native.inflate_chunks(parts,None):
                decoded.update(block)
                total+=len(block)
            require(decoded.hexdigest()==state['entries'][key], 'Decoded record integrity failure')
            if num%25000==0:
                print('verified',num,round(clock()-start,2),flush=True)
    result.update(verified=num,decoded_bytes=total,verify_seconds=clock()-start)
    return result


def check_corruption(db, state):
    info=state['packed_entries']
    key=max(info,key=lambda k:info[k]['bytes'])
    first,count=db.execute('SELECT first_block,blocks FROM records JOIN blobs USING(first_block) '
                           'WHERE name=?',(key,)).fetchone()
    middle=first+count//2
    for sql in ('DELETE FROM chunks WHERE id=?','UPDATE chunks SET payload=zeroblob(length(payload)) WHERE id=?'):
        db.execute('BEGIN')
        try:
            db.execute(sql,(middle,))
            try:
                for _ in packed(db,key,info[key]):
                    pass
            except ValueError as exc:
                if str(exc)!='Packed record integrity failure':
                    raise
            else:
                raise AssertionError('Undetected corruption')
        finally:
            db.rollback()
    return dict(rejected_missing=True,rejected_altered=True)


def measure(args, source, path, state):
    target=args.out/'restored.cf'
    if args.mode=='restore':
        require(shutil.disk_usage(args.out).free>source.stat().st_size+2**30,'Insufficient working space')
        with closing(connect(path)) as db:
            return restore(db,target,state)
    if args.mode=='verify':
        return verify(target,state)
    if args.mode=='negative':
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True)) as db:
            return check_corruption(db,state)
    if args.mode in ('read','transaction'):
        return benchmark(source,path,state,args.ids,transaction=args.mode=='transaction')
    raise ValueError('Unknown experiment stage')


def benchmark(source,path,state,ids,*,transaction):
    require(len(ids)==3,'Supply module, form and metadata UUIDs')
    def sets(oid):
        return [oid,*sorted(state['objects'][oid]['externals'])]
    cases={label:sets(oid) for label,oid in zip(('module','form','metadata'),ids)}
    keys=list(dict.fromkeys([state['root_id'],*sum(cases.values(),[])]))
    require(max(state['packed_entries'][k]['bytes'] for k in keys)<16*CHUNK,'Use small records')
    start=clock()
    with closing(connect(path,transaction=transaction)) as db:
        require(db.execute('SELECT sha FROM snapshot').fetchone()[0]==state['cf_sha256'],'Incorrect source')
        def sql_read(key):
            value=b''.join(packed(db,key,state['packed_entries'][key]))
            return value,native.inflate(value)
        def selected(reader,names):
            for key in names:
                enc,raw=reader(key)
                if reader is not sql_read:
                    info=state['packed_entries'][key]
                    require(len(enc)==info['bytes'] and hashlib.sha256(enc).hexdigest()==info['sha256'],
                            'Invalid packed CF')
                require(hashlib.sha256(raw).hexdigest()==state['entries'][key], 'Wrong raw data')
        sample=[state['root_id'],*cases['module']]
        selected(sql_read,sample)
        first_sql=(clock()-start)*1000
        start=clock()
        with cf_records.open_cf_records(source,file_backed=True) as cf_read:
            selected(cf_read,sample)
        first_cf=(clock()-start)*1000
        result=dict(first_sql_ms=first_sql,first_cf_ms=first_cf)
        def sample_time(reader,names):
            start=time.perf_counter_ns()
            selected(reader,names)
            return (time.perf_counter_ns()-start)/1000000
        with cf_records.open_cf_records(source,file_backed=True) as cf_read:
            for label,names in cases.items():
                for suffix,group in [('',names),('_root',[state['root_id'],*names])]:
                    rows={'sql':[],'cf':[]}
                    readers=[('sql',sql_read),('cf',cf_read)]
                    for backend,read in readers:
                        selected(read,group)
                    for turn in range(51):
                        for backend,read in readers[::1 if turn%2 else -1]:
                            rows[backend].append(sample_time(read,group))
                    row=dict(count=len(group),packed_bytes=sum(state['packed_entries'][k]['bytes'] for k in group))
                    for backend,values in rows.items():
                        row[backend+'_ms']=statistics.median(values)
                        row[backend+'_p95_ms']=sorted(values)[48]
                    result[label+suffix]=row
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('mode')
    parser.add_argument('ids',nargs='*')
    args=parser.parse_args()
    state=cache.Cache(args.cache).load_index()
    source=args.cache/'generations'/state['generation']/'base.cf'
    folder=args.out
    path=folder/'native.sqlite3'
    require(not folder.resolve().is_relative_to(args.cache.resolve()), 'Use an isolated output directory')
    if args.mode=='ingest':
        require(shutil.disk_usage(folder).free>source.stat().st_size*2+2**31,'Insufficient working space')
        path.touch(exist_ok=False)
        result=ingest(source,path,state)
        result['index_bytes']=(args.cache/workspace_index.DATABASE).stat().st_size
    else:
        result=measure(args,source,path,state)
    print(result,flush=True)
    (folder/(args.mode+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
