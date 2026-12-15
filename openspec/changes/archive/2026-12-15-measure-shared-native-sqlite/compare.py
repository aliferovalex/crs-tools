"""Compare three local CF caches. No server credentials or network calls."""
import argparse
from contextlib import closing
from itertools import combinations
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import time

import repository_cache as cache

specs = next(parent for parent in Path(__file__).resolve().parents if parent.name == 'openspec')
previous = specs/'changes/archive/2026-12-15-verify-sqlite-native-record-store/experiment.py'
spec = importlib.util.spec_from_file_location('single_snapshot', previous)
one = importlib.util.module_from_spec(spec)
spec.loader.exec_module(one)
require = one.require


def snapshot(folder):
    state = cache.Cache(folder).load_index()
    source = folder/'generations'/state['generation']/'base.cf'
    require(state['entries'].keys() == state['packed_entries'].keys(), 'Incomplete packed inventory')
    return state,source


def compare(paths):
    sizes, decoded, groups, rows, heads = {}, {}, {}, {}, {}
    same_names = {}
    seen = set()
    for name,folder in paths.items():
        state, source = snapshot(folder)
        heads[name] = [state[key] for key in ('repository_id','repository_version','generation','cf_sha256')]
        current = groups[name] = set()
        total = 0
        mapping = {}
        for key,info in state['packed_entries'].items():
            token = bytes.fromhex(info['sha256'])
            size = info['bytes']
            require(len(token)==32 and size>0 and sizes.setdefault(token,size)==size,'Invalid packed identity')
            raw = state['entries'][key]
            require(decoded.setdefault(token,raw)==raw,'Conflicting decoded fingerprints')
            total += size
            current.add(token)
            mapping[key] = token
        same_names[name] = mapping
        rows[name] = dict(cf=source.stat().st_size, records=len(mapping), packed=total,
                          unique=len(current), unique_bytes=sum(sizes[t] for t in current),
                          added_unique_bytes=sum(sizes[t] for t in current-seen))
        seen.update(current)
        del state
    # Copies may share both the depot UUID and root UUID. Keep separate profile slots.
    require(len({p.resolve() for p in paths.values()})==3,'Expected three distinct cache locations')
    counts, matches = {}, {}
    for n in (1,2,3):
        for names in combinations(paths,n):
            common = set.intersection(*(groups[name] for name in names))
            only = common.difference(*(v for k,v in groups.items() if k not in names))
            keys = set.intersection(*(set(same_names[k]) for k in names))
            identical = [key for key in keys if len({same_names[k][key] for k in names})==1]
            label = '+'.join(names)
            counts[label] = dict(shared=len(common), shared_bytes=sum(sizes[t] for t in common),
                                 exclusive=len(only), exclusive_bytes=sum(sizes[t] for t in only))
            if n>1:
                matches[label] = dict(common_names=len(keys), identical=len(identical),
                    same_decoded_only=sum(len({decoded[same_names[k][key]] for k in names})==1
                                          for key in keys)-len(identical))
    require(sum(v['exclusive_bytes'] for v in counts.values())==sum(sizes.values()), 'Invalid partition')
    biggest = max(sizes,key=sizes.get)
    return dict(sources=rows,counts=counts,matches=matches,unique=len(sizes),unique_bytes=sum(sizes.values()),
                largest=sizes[biggest],largest_in=[k for k,v in groups.items() if biggest in v],
                sum_cf=sum(v['cf'] for v in rows.values()),sum_packed=sum(v['packed'] for v in rows.values()),
                sum_unique=sum(v['unique_bytes'] for v in rows.values()),heads=heads)


def validate_head(state, before):
    require([state[key] for key in ('repository_id','repository_version','generation','cf_sha256')]==before,
            'Source generation changed')


def add_source(db,slot,label,folder,expected,known):
    state,source = snapshot(folder)
    validate_head(state,expected['heads'][label])
    require(one.digest(source)==state['cf_sha256'],'Source checksum failed')
    print(label,'source SHA-256 verified',flush=True)
    metadata = one.hashlib.sha256()
    with one.catalog(source) as (src,cf):
        require(cf.files.keys()==state['packed_entries'].keys(),'Source record set changed')
        db.execute('INSERT INTO snapshots VALUES (?,?,?,?,?,?,?,?)',
                   (slot,label,state['repository_id'],state['repository_version'],state['cf_sha256'],
                    src[:cf.offset],int(isinstance(cf,one.container.Container64)),cf.default_block_size))
        toc = one.container.Document(cf).read(src,cf.header_size,cf.index_block_size)
        pointers = struct.iter_unpack('<3'+cf.index_fmt,toc)
        counter = db.execute('SELECT coalesce(max(id),0)+1 FROM chunks').fetchone()[0]
        for num,(key,(header,offset,_)) in enumerate(zip(cf.files,pointers,strict=True),1):
            attr = one.container.Document(cf).read(src,header)
            require(offset==cf.files[key][1] and attr[20:].decode('utf-16-le').split('\0')[0]==key,
                    'Header disagrees with catalog')
            info = state['packed_entries'][key]
            token = bytes.fromhex(info['sha256'])
            fresh = token not in known
            first = known.setdefault(token,counter)
            for block in one.checked(one.source_parts(src,cf,key),info):
                if fresh:
                    for part in range(0,len(block),one.CHUNK):
                        db.execute('INSERT INTO chunks VALUES (?,?)',(counter,block[part:part+one.CHUNK]))
                        counter += 1
            if fresh:
                db.execute('INSERT INTO blobs VALUES (?,?,?,?)',(first,token,info['bytes'],counter-first))
            db.execute('INSERT INTO records VALUES (?,?,?,?)',(slot,key,attr,first))
            metadata.update(one.hashlib.sha256(attr).digest()+token)
            if num%50000==0:
                print(label,num,flush=True)
    return metadata.hexdigest()


def build(paths,path,expected):
    require(shutil.disk_usage(path.parent).free>expected['unique_bytes']+2**31,'Insufficient working space')
    path.touch(exist_ok=False)
    result = {}
    known = {}
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA page_size=4096;
            CREATE TABLE snapshots(slot INTEGER PRIMARY KEY, label TEXT UNIQUE, repository TEXT,
                                   version TEXT, sha TEXT, prefix BLOB, wide INT, block_size INT);
            CREATE TABLE records(slot INTEGER, name TEXT, attr BLOB, first_block INTEGER, UNIQUE(slot,name));
            CREATE TABLE blobs(first_block INTEGER PRIMARY KEY, digest BLOB UNIQUE, size INTEGER, blocks INTEGER);
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, payload BLOB NOT NULL);
        """)
        for slot,(label,folder) in enumerate(paths.items(),1):
            start = time.perf_counter()
            with db:
                db.execute('BEGIN')
                proof = add_source(db,slot,label,folder,expected,known)
            size = db.execute('PRAGMA page_size').fetchone()[0]*db.execute('PRAGMA page_count').fetchone()[0]
            result[label] = dict(bytes=size,proof=proof,seconds=time.perf_counter()-start)
            print(label,result[label],flush=True)
    require(path.stat().st_size==size and len(known)==expected['unique'],'Unexpected shared database size')
    result['database_bytes'] = size
    result['saving_bytes'] = expected['sum_cf']-size
    return result


def verify(paths,path,expected):
    build_info = json.loads((path.parent/'build.json').read_bytes())
    require(path.stat().st_size==build_info['database_bytes'],'Unexpected database length')
    totals = {}
    with closing(one.connect(path)) as db:
        require(db.execute('PRAGMA quick_check').fetchall()==[('ok',)],'SQLite structure failed')
        require(db.execute('SELECT count(*) FROM snapshots').fetchone()[0]==len(paths),'Wrong snapshot count')
        for slot,(label,folder) in enumerate(paths.items(),1):
            state,_ = snapshot(folder)
            validate_head(state,expected['heads'][label])
            row = db.execute('SELECT label,repository,version,sha FROM snapshots WHERE slot=?',(slot,)).fetchone()
            require(row==(label,state['repository_id'],state['repository_version'],state['cf_sha256']),'Wrong snapshot')
            records = state['packed_entries']
            proof = one.hashlib.sha256()
            seen = set()
            for key,attr,token,size in db.execute('SELECT r.name,r.attr,b.digest,b.size FROM records r '
                    'JOIN blobs b USING(first_block) WHERE r.slot=? ORDER BY r.rowid',(slot,)):
                require(records[key]==dict(bytes=size,sha256=token.hex()),'Incorrect snapshot mapping')
                proof.update(one.hashlib.sha256(attr).digest()+token)
                seen.add(key)
            require(records.keys()==seen and proof.hexdigest()==build_info[label]['proof'],'Wrong attributes or order')
            totals[label] = len(seen)
            print(label,len(seen),'bindings verified',flush=True)
            del state
        first_free = 1
        total = count = 0
        for first,token,size,n in db.execute('SELECT first_block,digest,size,blocks FROM blobs ORDER BY first_block'):
            require(first==first_free,'Lost or overlapping blocks')
            for _ in one.checked(one.blocks(db,first,n),dict(bytes=size,sha256=token.hex())):
                pass
            first_free += n
            total += size
            count += 1
        require(db.execute('SELECT count(*) FROM chunks').fetchone()[0]==first_free-1,'Unexpected blocks')
        require(total==expected['unique_bytes'] and count==expected['unique'],'Incomplete data')
    return dict(records=totals,unique=count,bytes=total,quick_check='ok')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['compare','build','verify'])
    parser.add_argument('output',type=Path)
    parser.add_argument('caches',type=Path,nargs=3)
    args = parser.parse_args()
    paths = dict(zip(('Dev','Test','Release'),args.caches))
    require(all(not args.output.resolve().is_relative_to(p.resolve()) for p in paths.values()),'Use an isolated directory')
    db = args.output/'shared.sqlite3'
    if args.stage=='compare':
        result = compare(paths)
    else:
        original = json.loads((args.output/'compare.json').read_bytes())
        result = (build if args.stage=='build' else verify)(paths,db,original)
    print(json.dumps({k:v for k,v in result.items() if k!='heads'}), flush=True)
    (args.output/(args.stage+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
