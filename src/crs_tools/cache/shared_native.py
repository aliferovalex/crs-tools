"""Shared packed records. CF and CFE own independent snapshot bindings."""
from contextlib import closing, contextmanager
import hashlib
import heapq
import json
import mmap
import os
from pathlib import Path
import sqlite3
import struct
import uuid
import zlib

from crs_tools.formats import cf_container
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import metadata_identifiers
from crs_tools.cache import baseline_state, repository_cache as cache
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits


DATABASE = 'native.sqlite3'
CHUNK = 1024 * 1024
_SCHEMA = (
    'CREATE TABLE snapshots (env TEXT PRIMARY KEY, generation TEXT NOT NULL, state BLOB NOT NULL, proof BLOB NOT NULL)',
    'CREATE TABLE blobs (id INTEGER PRIMARY KEY, sha BLOB NOT NULL UNIQUE, size INTEGER NOT NULL)',
    'CREATE TABLE chunks (blob INTEGER REFERENCES blobs ON DELETE CASCADE, part INTEGER, data BLOB NOT NULL, '
    'PRIMARY KEY(blob,part)) WITHOUT ROWID',
    'CREATE TABLE records (env TEXT NOT NULL REFERENCES snapshots(env), name TEXT NOT NULL, '
    'blob INTEGER NOT NULL REFERENCES blobs, decoded BLOB NOT NULL, attr BLOB NOT NULL, UNIQUE(env,name))',
    'CREATE INDEX record_users ON records(blob)',
)
_SELECT = 'SELECT name,decoded,attr,blob,sha,size FROM records JOIN blobs ON blobs.id=records.blob WHERE env=?'
_ROWS = _SELECT + ' ORDER BY records.rowid'


@contextmanager
def database(path, *, write=False, checkpoints=False):
    try:
        with _transaction(path, write, checkpoints) as db:
            yield db
    except sqlite3.Error as error:
        raise ValueError('Shared native database error: '+str(error)) from error


@contextmanager
def _transaction(path, write, checkpoints=False):
    if path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError('Unsafe shared native database path')
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    uri = path.as_uri() + ('?mode=rwc' if write else '?mode=rw' if checkpoints else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        version, = db.execute('PRAGMA user_version').fetchone()
        if write and not version and not db.execute('SELECT 1 FROM sqlite_master').fetchone():
            for sql in _SCHEMA:
                db.execute(sql)
            db.execute('PRAGMA user_version=1')
        elif version != 1 or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks'").fetchone():
            raise ValueError('Unknown shared native database')
        yield db


def _checked(parts, sha, size, *, stream=None):
    checksum = hashlib.sha256()
    wire = hashlib.sha1() if stream else None
    remaining = size
    for part in parts:
        remaining -= len(part)
        if remaining < 0:
            raise ValueError('Oversized shared native record')
        checksum.update(part)
        if wire:
            wire.update(part)
        yield part
    if remaining or checksum.digest() != sha:
        raise ValueError('Shared native record checksum mismatch')
    if wire:
        cache.check_packed_stream(*stream, wire.hexdigest())


def _parts(db, blob, sha, size):
    rows = db.execute('SELECT data FROM chunks WHERE blob=? ORDER BY part', (blob,))
    return _checked((data for data, in rows), sha, size)


def _put(db, space, info, parts):
    sha, size = bytes.fromhex(info['sha256']), info['bytes']
    row = db.execute('SELECT id,size FROM blobs WHERE sha=?', (sha,)).fetchone()
    if row:
        if row[1] != size:
            raise ValueError('Shared native record length mismatch')
        for _ in _parts(db, row[0], sha, size):
            pass
        for _ in _checked(parts, sha, size):
            pass
        return row[0]
    space.consume(size)
    blob = db.execute('INSERT INTO blobs(sha,size) VALUES (?,?)', (sha, size)).lastrowid
    blocks = (memoryview(part)[i:i+CHUNK] for part in _checked(parts, sha, size)
              for i in range(0, len(part), CHUNK))
    db.executemany('INSERT INTO chunks VALUES (?,?,?)', ((blob, i, block) for i, block in enumerate(blocks)))
    return blob


def _proof(header, env):
    return hashlib.sha256(env.encode() + b'\0' + header)


def _bind(proof, name, decoded, attr, blob, sha, size):
    if len(decoded) != 32 or len(sha) != 32 or size <= 0 or attr[20:].decode('utf-16-le').partition('\0')[0] != name:
        raise ValueError('Invalid shared native record binding')
    proof.update(struct.pack('<QQ', len(attr), size) + attr + decoded + sha)


def _service(db, records, state, *, tokens=None):
    service = {}
    for name in cache.SERVICE:
        raw = native.inflate(b''.join(_parts(db, *records[name])))
        if cache.digest(raw) != state['entries'][name]:
            raise ValueError('Invalid shared native service record')
        service[name] = raw
    cache.validate_inventory(state['entries'], service, state['root_id'], state['objects'], service_tokens=tokens)
    return service


def _inventory(db, env):
    row = db.execute('SELECT generation,state,proof FROM snapshots WHERE env=?', (env,)).fetchone()
    if not row:
        raise ValueError('Missing shared native snapshot')
    generation, header, expected = row
    proof = _proof(header, env)
    entries, packed, records = {}, {}, {}
    for item in db.execute(_ROWS, (env,)):
        _bind(proof, *item)
        name, decoded, _, blob, sha, size = item
        entries[name] = decoded.hex()
        packed[name] = dict(sha256=sha.hex(), bytes=size)
        if name in cache.SERVICE:
            records[name] = (blob, sha, size)
    if proof.digest() != expected:
        raise ValueError('Shared native snapshot checksum mismatch')
    state = json.loads(zlib.decompress(header))
    if state['generation'] != generation:
        raise ValueError('Shared native generation mismatch')
    state.update(entries=entries, packed_entries=packed)
    return state, records


def _snapshot(db, env, *, tokens=None):
    state, records = _inventory(db, env)
    if records.keys() != cache.SERVICE:
        raise ValueError('Shared native snapshot checksum mismatch')
    return state, _service(db, records, state, tokens=tokens)


def _head(db, env):
    row = db.execute('SELECT generation FROM snapshots WHERE env=?', (env,)).fetchone()
    return row and row[0]


def _has_history(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_points'").fetchone()


def _collect(db):
    protected = (' AND NOT EXISTS (SELECT 1 FROM history_parts WHERE history_parts.blob=blobs.id)'
                 if _has_history(db) else '')
    return db.execute('DELETE FROM blobs WHERE NOT EXISTS '
                      '(SELECT 1 FROM records WHERE records.blob=blobs.id)' + protected).rowcount


def release_history(db, env, generation, points, *, apply=False, replay=False):
    """Inspect only the selected manifests and their reverse blob references."""
    if (_head(db, env) != generation or not _has_history(db)
            or db.execute('PRAGMA foreign_keys').fetchone() != (1,) or not db.in_transaction):
        raise ValueError('history_basis_changed')
    candidates = {}
    found = set()
    for ref, link in points.items():
        point = link['id']
        row = db.execute('SELECT manifest FROM history_points WHERE id=?', (point,)).fetchone()
        if not row and replay:
            continue
        if not row or hashlib.sha256(row[0]).hexdigest() != link['sha256']:
            raise ValueError('history_manifest_changed')
        doc = json.loads(row[0])
        if (doc['env'] != env or doc['generation'] != generation or doc['id'] != point
                or doc['binding']['ref'] != ref or doc['binding']['environment'] != link['environment']
                or doc['binding']['baseline'] != link['baseline'] or point in found):
            raise ValueError('history_binding_changed')
        found.add(point)
        hashes = {}
        for key, blob, sha, size in db.execute(
                'SELECT name,blob,sha,size FROM history_parts JOIN blobs ON blobs.id=history_parts.blob '
                'WHERE point=?', (point,)):
            candidates[blob] = size
            hashes[key] = sha.hex()
        if hashes != doc['hashes']:
            raise ValueError('history_parts_changed')
    if found and len(found) != len(points):
        raise ValueError('incomplete_history_receipt')
    free = {}
    for blob, size in candidates.items():
        if db.execute('SELECT 1 FROM records INDEXED BY record_users WHERE blob=? LIMIT 1', (blob,)).fetchone():
            continue
        users = db.execute('SELECT point FROM history_parts INDEXED BY history_users WHERE blob=?', (blob,))
        if all(point in found for point, in users):
            free[blob] = size
    if apply:
        db.executemany('DELETE FROM history_points WHERE id=?', ((key,) for key in found))
        removed = db.executemany('DELETE FROM blobs WHERE id=? AND NOT EXISTS '
            '(SELECT 1 FROM records WHERE blob=blobs.id) AND NOT EXISTS '
            '(SELECT 1 FROM history_parts WHERE blob=blobs.id)', ((key,) for key in free))
        if removed.rowcount != len(free):
            raise ValueError('history_users_changed')
    return dict(points=len(found), blobs=len(free), logical_bytes=sum(free.values()))


def _retain(db, env, generation, protected):
    """Keep one frozen native inventory. Only bindings are copied, never blob data."""
    pinned = env + ':xml'
    prior = _head(db, pinned)
    if prior == generation:
        return
    if prior and protected and _snapshot(db, pinned)[0]['repository_version'] in protected:
        raise ValueError('pending_receipt')
    header, = db.execute('SELECT state FROM snapshots WHERE env=?', (env,)).fetchone()
    proof = _proof(header, pinned)
    for row in db.execute(_ROWS, (env,)):
        _bind(proof, *row)
    db.execute('DELETE FROM records WHERE env=?', (pinned,))
    db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?)', (pinned,generation,header,proof.digest()))
    db.execute('INSERT INTO records SELECT ?,name,blob,decoded,attr FROM records WHERE env=? ORDER BY rowid',
               (pinned,env))


def _write(path, env, state, entries, rows, *, previous=None, removed=(), verify=None, retain=False,
           index=None, basis=None):
    generation = uuid.uuid4().hex
    meta = {k: state[k] for k in ('objects','platform','root_id','repository_version','repository_id')}
    if 'repository_number' in state:
        meta['repository_number'] = state['repository_number']
    meta.update(generation=generation)
    if previous is not None and not env.startswith('cfe:'):
        # Older snapshots reproduce their exact imported CF, including its order.
        meta['cf_order'] = 'name'
    space = limits.OutputSpace(path.parent, purpose='shared native cache')
    with database(path, write=True) as db:
        if _head(db, env) != previous:
            raise ValueError('Shared native cache changed before publication')
        if previous is None:
            prior = None
            db.execute("INSERT INTO snapshots VALUES (?,?,X'',X'')", (env, generation))
        else:
            if basis is not None:
                basis.check(db)
                prior = basis.state
            else:
                prior, _ = _inventory(db, env) if env.startswith('cfe:') else _snapshot(db, env)
            if retain and all(prior[k] == retain[k] for k in _IDENTITY):
                _retain(db, env, previous, retain.get('protected_versions'))
        db.executemany('DELETE FROM records WHERE env=? AND name=?', ((env, k) for k in removed))
        for name, info, parts, attr in rows:
            blob = _put(db, space, info, parts)
            db.execute('INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(env,name) DO UPDATE SET '
                       'blob=excluded.blob,decoded=excluded.decoded,attr=excluded.attr',
                       (env, name, blob, bytes.fromhex(entries[name]), attr))
        if index is not None:
            meta['objects']['dependencies'] = index(db, prior)
        header = zlib.compress(json.dumps(meta, separators=(',', ':')).encode(), 1)
        proof = _proof(header, env)
        count = 0
        for item in db.execute(_ROWS, (env,)):
            _bind(proof, *item)
            if entries.get(item[0]) != item[1].hex():
                raise ValueError('Shared native record differs from expected content')
            count += 1
        if count != len(entries):
            raise ValueError('Shared native inventory changed')
        db.execute('UPDATE snapshots SET generation=?,state=?,proof=? WHERE env=?',
                   (generation, header, proof.digest(), env))
        # Only the last owner releases a payload. SQLite reuses its pages on later writes.
        released = _collect(db)
        if verify:
            verify()
    return dict(generation=generation, repository_version=state['repository_version'],
                repository_id=state['repository_id'], root_id=state['root_id'], released_blobs=released)


def _import_rows(path, state):
    with path.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as src:
        base = cf_records.primary_container_offset(src)
        reader = cf_container.detect_format(src, base)
        entries = state['packed_entries']
        remaining = set(entries)
        for name, size, offset, attr in reader.iter_members(src, base):
            if name not in remaining or entries[name]['bytes'] != size:
                raise ValueError('Shared import inventory mismatch')
            remaining.remove(name)
            yield name, entries[name], cf_container.MemberData(reader, src, offset), attr
        if remaining:
            raise ValueError('Shared import inventory mismatch')


def _changes(updates, packed):
    for name in sorted(updates.keys() | packed.keys()):
        value = packed[name] if name in packed else updates[name]
        data = value.load(name) if isinstance(value, cf_records.RecordUpdate) else value
        if name not in packed:
            data = native.compress(data)
        attr = bytes(20) + name.encode('utf-16-le') + bytes(4)
        yield name, dict(bytes=len(data), sha256=cache.digest(data)), (data,), attr


def _members(db, env, sizes, replacements, ordered):
    query = _SELECT + ' ORDER BY records.name' if ordered else _ROWS
    for name, _, attr, blob, sha, size in db.execute(query, (env,)):
        if name in sizes and name not in replacements:
            yield name, attr, size, _parts(db, blob, sha, size)


def _replacements(replacements):
    for name, info, parts, attr in _changes({}, replacements):
        yield name, attr, info['bytes'], parts


def _restore(db, env, state, target, *, replacements=None):
    sizes = state['packed_entries']
    packed_versions = {name: version for obj in state['objects'].values()
                       for name, version in obj['externals'].items()
                       if repository_metadata.PACKED_VERSION.fullmatch(version)}
    upper = 1024 + sum(row['bytes'] + 2048 + len(name.encode('utf-16-le')) for name, row in sizes.items())
    wide = upper >= cf_records.FORMAT15_OFFSET_LIMIT
    writer = (cf_container.Container64 if wide else cf_container.Container)()
    budget = limits.get('cf_bytes', file_backed=True)
    space = limits.OutputSpace(target.parent, purpose='shared CF assembly')
    with target.open('xb', buffering=CHUNK) as f:
        prefix = cf_records.format16_preamble() if wide else b''
        f.write(prefix)
        writer.file = cf_records._OffsetWriter(f, len(prefix)) if prefix else f
        writer.write_header(len(sizes))
        # Designer can stall on new members appended after the versions table.
        members = _members(db, env, sizes, replacements or {}, bool(replacements) or state.get('cf_order') == 'name')
        if replacements:
            members = heapq.merge(members, _replacements(replacements), key=lambda row: row[0])
        for name, attr, size, chunks in members:
            cf_records._reserve_cf_member(writer, name, size, space)
            header = cf_container.Document(writer).write_chunks((attr,), len(attr), doc_size=len(attr), append=True)
            offset = cf_container.Document(writer).write_chunks(
                chunks, size, doc_size=size, min_block_size=writer.default_block_size, append=True)
            writer.toc.append((header, offset))
            if budget is not None and f.tell() > budget:
                raise ValueError('Oversized assembled CF')
        writer.write_table_off_content()
    # Read the completed file independently, including streams larger than one BLOB.
    if budget is not None and target.stat().st_size > budget:
        raise ValueError('Oversized assembled CF')
    for name, info, parts, attr in _import_rows(target, state):
        checksum = hashlib.sha256()
        stream = (name, packed_versions[name]) if name in packed_versions else None
        chunks = _checked(parts, bytes.fromhex(info['sha256']), info['bytes'], stream=stream)
        for block in native.inflate_chunks(chunks, limits.get('record_bytes', file_backed=True)):
            checksum.update(block)
        if checksum.hexdigest() != state['entries'][name]:
            raise ValueError('Restored native record checksum mismatch: '+name)


_IDENTITY = ('repository_id', 'platform', 'root_id', 'repository_version')


def _match(index, snapshot):
    if (index.get('shared_generation', snapshot['generation']) != snapshot['generation']
            or any(index.get(k) != snapshot[k] for k in (*_IDENTITY, 'objects', 'entries', 'packed_entries'))):
        raise ValueError('Shared and local cache disagree on the same revision')


def root_feature(index, store, *, previous=False):
    """Prove the one CF root stream omitted by hierarchical Designer dumps."""
    root = index['root_id']
    owner = index['objects'][root]
    keys = [k for k in owner['externals'] if k.endswith('.d')]
    if not keys:
        return None
    if (len(keys) != 1 or store is None or owner['parent_id'] != native.ZERO
            or owner['class_id'] != metadata_identifiers.class_id('Configuration')):
        raise ValueError('Root .d requires a unique configuration owner and shared snapshot')
    key, = keys
    # reader checks the version table, snapshot identity, packed and decoded hashes.
    with store.reader(index, previous=previous) as read:
        raw = read(key)[1]
    native.require_root_companion(raw)
    return dict(root_id=root, key=key, version=owner['externals'][key],
                sha256=index['entries'][key], generation=index['generation'],
                repository_version=index['repository_version'])


def _record_reader(db, env, index):
    streams = {k:v for obj in index['objects'].values() for k,v in obj['externals'].items()
               if repository_metadata.PACKED_VERSION.fullmatch(v)}

    def read(name):
        packed = SharedCache._selected(db, env, index, (name,))[name]
        if name in streams:
            cache.check_packed_stream(name, streams[name], hashlib.sha1(packed).hexdigest())
        raw = native.inflate(packed)
        if cache.digest(raw) != index['entries'][name]:
            raise ValueError('Decoded shared record checksum mismatch: ' + name)
        return packed, raw

    return read


def _restore_context(db, env, state, service, target, *, omit=(), historical=None, packed=None):
    updates = {}
    if historical is not None:
        if omit or not packed or not packed.keys() <= state['entries'].keys() - cache.SERVICE:
            raise ValueError('Invalid historical platform context')
        state['objects'] = historical
        updates.update(packed)
        updates['versions'] = native.compress(cache.service_versions(service, historical))
    elif omit:
        streams = {key for obj in state['objects'].values() for key in obj['externals']}
        if not set(omit) <= streams:
            raise ValueError('Only external streams can be omitted from platform input')
        # Check compressed bytes without inflating or writing unchanged payloads.
        for _, _, _, chunks in _members(db, env, omit, {}, False):
            for _ in chunks:
                pass
        table = cache.versions(service['versions'])
        for key in omit:
            del table[key]
            del state['packed_entries'][key]
        updates['versions'] = native.compress(cache.version_bytes(table))
    for key, data in updates.items():
        state['entries'][key] = native.inflated_fingerprint(data)[1]
        state['packed_entries'][key] = dict(bytes=len(data), sha256=cache.digest(data))
    _restore(db, env, state, target, replacements=updates)


class _HistoryReader:
    def __init__(self, db, env, state, service, check, checkpoint_path):
        self.checkpoint_path = checkpoint_path
        self.db, self.env, self.check = db, env, check
        self.state, self.service = state, service
        self._read = _record_reader(db, env, state)

    def __call__(self, name):
        with self.db:
            self.check()
            return self._read(name)

    def save_point(self, binding, payload, records):
        """One short transaction before the Git checkpoint. No snapshot pointer changes."""
        db = self.db
        point = uuid.uuid4().hex
        hashes = {k:hashlib.sha256(v).hexdigest() for k,v in records.items()}
        manifest = json.dumps(dict(id=point, env=self.env, generation=self.state['generation'],
                                   binding=binding, payload=payload, hashes=hashes),
                              sort_keys=True, separators=(',', ':')).encode()
        space = limits.OutputSpace(self.checkpoint_path.parent, purpose='native history')
        space.consume(len(manifest))
        with db:
            db.execute('BEGIN IMMEDIATE')
            self.check(db)
            db.execute('CREATE TABLE IF NOT EXISTS history_points (id TEXT PRIMARY KEY, manifest BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS history_parts (point TEXT REFERENCES history_points(id) '
                       'ON DELETE CASCADE, name TEXT, blob INTEGER NOT NULL REFERENCES blobs, '
                       'PRIMARY KEY(point,name)) WITHOUT ROWID')
            db.execute('CREATE INDEX IF NOT EXISTS history_users ON history_parts(blob)')
            db.execute('INSERT INTO history_points VALUES (?,?)', (point, manifest))
            for key, raw in records.items():
                blob = _put(db, space, dict(bytes=len(raw), sha256=hashes[key]), (raw,))
                db.execute('INSERT INTO history_parts VALUES (?,?,?)', (point,key,blob))
        # A local commit changes the file stamp but not this connection's data_version.
        with db:
            self.check(own_commit=True)
        return dict(id=point, sha256=hashlib.sha256(manifest).hexdigest())

    def load_point(self, link, binding):
        with self.db as db:
            self.check()
            if not _has_history(db):
                return None
            row = db.execute('SELECT manifest FROM history_points WHERE id=?', (link['id'],)).fetchone()
            if not row or hashlib.sha256(row[0]).hexdigest() != link['sha256']:
                return None
            doc = json.loads(row[0])
            if (doc['id'] != link['id'] or doc['env'] != self.env or doc['binding'] != binding
                    or doc['generation'] != self.state['generation']):
                return None
            values = {}
            for key, blob, sha, size in db.execute(
                    'SELECT name,blob,sha,size FROM history_parts JOIN blobs ON blobs.id=history_parts.blob '
                    'WHERE point=?', (link['id'],)):
                if doc['hashes'].get(key) != sha.hex():
                    return None
                values[key] = b''.join(_parts(db, blob, sha, size))
            if values.keys() != doc['hashes'].keys():
                return None
            return doc['payload'], values

    def restore_context(self, target, historical, packed):
        # The platform projection mutates only its own maps, never the watched snapshot.
        state = dict(self.state, entries=dict(self.state['entries']),
                     packed_entries=dict(self.state['packed_entries']))
        with self.db:
            self.check()
            _restore_context(self.db, self.env, state, self.service, target,
                             historical=historical, packed=packed)


class SharedCache(cache.Cache):
    """Reuse the CF delta planner and packet validation with SQLite publication."""

    def __init__(self, directory, shared):
        super().__init__(directory)
        self.path = Path(shared).resolve() / DATABASE
        self.env = cache.digest(os.path.normcase(str(self.directory)).encode())

    def exists(self):
        if not self.path.is_file():
            return False
        with database(self.path) as db:
            return _head(db, self.env) is not None

    def load_metadata(self):
        with database(self.path) as db:
            state, service = _snapshot(db, self.env)
        return state, service, None

    @contextmanager
    def delta_source(self):
        tokens = {}
        with self._observe(tokens=tokens) as (_, state, service, check):
            yield cache.DeltaSource(state, service, None, tokens, check)

    @contextmanager
    def _observe(self, *, tokens=None, checkpoints=False):
        """Watch commits on one connection without holding a read lock across RPC."""
        path, env = self.path, self.env
        stamp = cache.cf_stamp(path)
        with database(path, checkpoints=checkpoints) as observer:
            version = observer.execute('PRAGMA data_version').fetchone()
            state, service = _snapshot(observer, env, tokens=tokens)
            observer.commit()

            def check(writer=None, *, own_commit=False):
                nonlocal version, stamp
                # The writer already holds BEGIN IMMEDIATE. A preview needs a fresh read view.
                if writer is None:
                    observer.execute('BEGIN')
                db = writer if writer is not None else observer
                current = cache.cf_stamp(path)
                if (path != self.path or env != self.env or current[:2] != stamp[:2]
                        or _head(db, env) != state['generation']):
                    raise ValueError('Shared native cache changed before publication')
                # data_version is only comparable on the same connection. A different
                # component may have committed in the meantime, so validate again.
                observed = observer.execute('PRAGMA data_version').fetchone()
                if own_commit and version and observed == version:
                    stamp = current
                if not version or current != stamp or observed != version:
                    if _snapshot(db, env) != (state, service):
                        raise ValueError('Shared native snapshot changed during delta')
                    if writer is None:
                        stamp, version = current, observed

            yield observer, state, service, check

    @contextmanager
    def history_reader(self, index, *, checkpoints=False):
        """Validate one CF basis per replay. Keep the connection, not a read lock."""
        with self._observe(checkpoints=checkpoints) as (db, state, service, check):
            _match(index, state)
            yield _HistoryReader(db, self.env, state, service, check, self.path if checkpoints else None)
            with db:
                check()

    def has_previous(self):
        with database(self.path) as db:
            return bool(_head(db, self.env + ':xml'))

    @contextmanager
    def reader(self, index, *, previous=False, verify_chunks=False):
        """Use one verified SQLite snapshot for the whole projection, even on a retry."""
        with database(self.path) as db:
            pinned = self.env + ':xml'
            env = pinned if previous and _head(db, pinned) else self.env
            state, _ = _snapshot(db, env)
            _match(index, state)
            if verify_chunks:
                # Before releasing a full CF, verify the actual bytes of each distinct blob.
                for blob, sha, size in db.execute(
                        'SELECT id,sha,size FROM blobs WHERE id IN (SELECT blob FROM records WHERE env=?)', (env,)):
                    for _ in _parts(db, blob, sha, size):
                        pass
            yield _record_reader(db, env, state)

    def restore_context(self, index, target, *, omit=(), historical=None, packed=None):
        """Build a private platform input, never a published cache generation."""
        with database(self.path) as db:
            state, service = _snapshot(db, self.env)
            _match(index, state)
            _restore_context(db, self.env, state, service, target, omit=omit, historical=historical, packed=packed)
        return target

    def decoded_chunks(self, index, name):
        """Read a large vendor record without joining its nested containers in RAM."""
        with database(self.path) as db:
            if _head(db, self.env) != index['shared_generation']:
                raise ValueError('Shared snapshot changed while reading a large stream')
            row = self._record(db, self.env, index, name)
            if row is None:
                raise ValueError('Shared stream content changed: '+name)
            digest = hashlib.sha256()
            for part in native.inflate_chunks(_parts(db, *row), limits.get('record_bytes', file_backed=True)):
                digest.update(part)
                yield part
            if digest.hexdigest() != index['entries'][name]:
                raise ValueError('Shared stream content changed: '+name)

    def selected(self, state, names):
        """Only reuse bytes proven by the caller's independent, pinned native index."""
        expected = state.get('packed_entries')
        if expected is None or not self.path.is_file():
            return {}
        with database(self.path) as db:
            return self._selected(db, self.env, state, sorted(names))

    @staticmethod
    def _record(db, env, state, name):
        row = db.execute('SELECT r.blob,b.sha,b.size,r.decoded FROM records r '
                         'JOIN blobs b ON r.blob=b.id WHERE r.env=? AND r.name=?',
                         (env, name)).fetchone()
        if row is not None:
            blob, sha, size, decoded = row
            if (state['packed_entries'][name] == dict(bytes=size, sha256=sha.hex())
                    and decoded.hex() == state['entries'][name]):
                return blob, sha, size
        return None

    @staticmethod
    def _selected(db, env, state, names):
        found = {}
        for name in names:
            row = SharedCache._record(db, env, state, name)
            if row is None:
                continue
            blob, sha, size = row
            if size > limits.get('record_bytes'):
                raise ValueError('Oversized selected native record')
            found[name] = b''.join(_parts(db, blob, sha, size))
        return found

    def adopt(self, binding):
        with self.locked(), cache.verified_generations() as check:
            state, _, path = super().load_metadata()
            if any(state[key] != binding[key] for key in ('repository_id','platform')):
                raise ValueError('Local CF belongs to another repository or platform')
            if 'packed_entries' not in state:
                state['packed_entries'] = cf_records.record_fingerprints(path)[0]
            with closing(_import_rows(path, state)) as rows:
                return _write(self.path, self.env, state, state['entries'], rows, verify=check)

    def publish(self, image, state, *, file_backed=False, packed_streams=None, verify=None, headers=None):
        packed_streams = packed_streams or {}
        entries = {name: value.sha256 if isinstance(value, cf_records.RecordUpdate) else cache.digest(value)
                   for name, value in image.items()}
        return _write(self.path, self.env, state, entries, _changes(image, packed_streams), verify=verify)

    def publish_delta(self, source, state, entries, updates, removed, source_sha256, *,
                      file_backed=False, packed_streams=None, verify=None, headers=None):
        retain = False
        if (self.directory/'baseline.json').is_file():
            active = baseline_state.header(self.directory)
            if 'git_xml' in active and active.get('kind') in ('partial', 'complete'):
                retain = dict(active, protected_versions=baseline_state.retained_inputs(self.directory, active).versions)
        return _write(self.path, self.env, state, entries, _changes(updates, packed_streams or {}),
                      previous=state['generation'], removed=removed, verify=verify, retain=retain, basis=source)

    def release_previous(self, version):
        """Only release a previous snapshot once the new XML pointer is durable."""
        pinned = self.env + ':xml'
        with database(self.path) as db:
            if not _head(db, pinned):
                return
        with self.locked(), database(self.path, write=True) as db:
            active = baseline_state.header(self.directory)
            if active['repository_version'] != version or not _head(db, pinned):
                return
            _, versions = baseline_state.retained_inputs(self.directory, active)
            if versions and _snapshot(db, pinned)[0]['repository_version'] in versions:
                return
            current, _ = _snapshot(db, self.env)
            if any(current[k] != active[k] for k in ('repository_id','repository_version','platform','root_id')):
                return
            db.execute('DELETE FROM records WHERE env=?', (pinned,))
            db.execute('DELETE FROM snapshots WHERE env=?', (pinned,))
            _collect(db)

    def publish_index_only(self, generation, verify):
        """Bind the local index to an existing SQLite generation without producing a CF."""
        local = cache.Cache(self.directory)
        with local.locked(), database(self.path) as db:
            state, _ = _snapshot(db, self.env)
            if state['generation'] != generation:
                raise ValueError('Shared snapshot advanced before index publication')
            current = local.load_index()
            if any(current[k] != state[k] for k in ('repository_id','root_id','platform')):
                raise ValueError('Shared cache belongs to another workspace')
            verify()
            if current['repository_version'] == state['repository_version']:
                _match(current, state)
                return
            identity = uuid.uuid4().hex
            folder = self.directory/'generations'/identity
            folder.mkdir(parents=True)
            local.publish_index(dict(state, schema=1, generation=identity, shared_generation=generation,
                                     cf_sha256=None))

    def _set_temporary(self, path, temporary):
        """Only a new workspace assembly can claim a file. Explicit exports revoke the claim."""
        pointer = json.loads((self.directory/'current.json').read_bytes())
        if path.parent.name != pointer['generation']:
            raise ValueError('Native cache generation changed')
        if temporary:
            pointer['temporary_cf'] = cache.cf_stamp(path)
        elif pointer.pop('temporary_cf', None) is None:
            return
        self.write_pointer(pointer)

    def materialize(self, generation, verify, *, temporary_cf=False):
        local = cache.Cache(self.directory)
        with local.locked(), database(self.path) as db:
            state, _ = _snapshot(db, self.env)
            if state['generation'] != generation:
                raise ValueError('Shared native cache changed before CF assembly')
            if (self.directory/'current.json').exists():
                current = local.load_index()
                if any(current[k] != state[k] for k in ('repository_id','platform','root_id')):
                    raise ValueError('Local CF belongs to another repository or root')
                if current['repository_version'] == state['repository_version']:
                    if any(current[k] != state[k] for k in ('objects','entries')):
                        raise ValueError('Shared and local cache disagree on the same revision')
                    path = self.directory/'generations'/current['generation']/'base.cf'
                    if not path.exists():
                        _match(current, state)
                        if path.resolve() != path or path.is_symlink():
                            raise ValueError('Unsafe shared export path')
                        # An explicit export must not alter an already published XML binding.
                        if current['cf_sha256'] is None:
                            path = path.with_name('export.cf')
                            if path.is_symlink() or path.resolve() != path:
                                raise ValueError('Unsafe shared export path')
                            if path.exists():
                                if cf_records.record_fingerprints(path)[0] != state['packed_entries']:
                                    raise ValueError('Shared export differs from verified snapshot')
                                verify()
                                return dict(generation=current['generation'],base_cf=str(path),assembled=False)
                        temporary = path.with_name(uuid.uuid4().hex + '.tmp')
                        try:
                            _restore(db, self.env, state, temporary)
                            if current['cf_sha256'] and cache.cf_digest(temporary) != current['cf_sha256']:
                                raise ValueError('Restored CF checksum mismatch')
                            verify()
                            os.link(temporary, path)
                        finally:
                            temporary.unlink(missing_ok=True)
                        if path.name == 'base.cf':
                            self._set_temporary(path, temporary_cf)
                        return dict(generation=current['generation'],base_cf=str(path),assembled=True)
                    _, path = local.load_state()
                    packed = current.get('packed_entries') or cf_records.record_fingerprints(path)[0]
                    if packed != state['packed_entries']:
                        raise ValueError('Shared and local cache disagree on packed records')
                    verify()
                    if not temporary_cf:
                        self._set_temporary(path, False)
                    return dict(generation=current['generation'], base_cf=str(path), assembled=False)
            folder = self.directory/'generations'/uuid.uuid4().hex
            folder.mkdir(parents=True)
            target = folder/'base.cf'
            try:
                _restore(db, self.env, state, target)
                verify()
                result = local.publish_state(target, dict(state,shared_generation=generation),
                                             state['entries'], state['packed_entries'], temporary_cf=temporary_cf)
            except Exception:
                target.unlink(missing_ok=True)
                raise
            return dict(result, assembled=True)


def available(directory, generation, shared):
    path = directory/'generations'/generation/'base.cf'
    if path.is_file():
        return True
    if not shared or path.is_symlink():
        return False
    local = cache.Cache(directory).load_index(keyed=True)
    if local['generation'] != generation:
        return False
    store = SharedCache(directory, shared)
    if local.get('shared_generation'):
        # Status only compares published pointers. Reads still verify the selected data.
        with database(store.path) as db:
            return _head(db, store.env) == local['shared_generation']
    with store.reader(cache.Cache(directory).load_index()):
        return True


def refresh(repository, directory, shared, *, binding=None, plan_only=False, materialize=False, temporary_cf=False):
    if plan_only and materialize:
        raise ValueError('Cannot materialize a preview')
    binding = binding or cache.repository_binding(repository)
    store = SharedCache(directory, shared)
    version = binding['repository_version']

    def verify():
        repository.check_version(version)

    result = None
    if not store.exists():
        if (store.directory/'current.json').exists():
            if plan_only:
                return cache.refresh_delta(repository, directory, binding=binding, plan_only=True)
            store.adopt(binding)
        else:
            if plan_only:
                raise ValueError('Initialize a native cache before previewing a delta')
            context = repository.context_graph(version)
            storage = repository.version_storage(version)
            try:
                result = store.bootstrap(dict(binding, context=context, storage_file=str(storage),
                                              repository_version_after=version), verify=verify)
            finally:
                storage.unlink(missing_ok=True)
    if result is None:
        result = cache.advance_delta(repository, store, binding=binding, plan_only=plan_only)
    result.pop('base_cf', None)
    result.update(shared_generation=result.pop('generation'), shared_cache=True)
    if materialize:
        result.update(store.materialize(result['shared_generation'], verify, temporary_cf=temporary_cf))
    return result


def refresh_workspace(repository, directory, binding, config, *, temporary_cf=False):
    """Provide a complete CF generation only when an XML consumer needs it."""
    if config.get('shared_native_directory'):
        return refresh(repository, directory, config['shared_native_directory'],
                       binding=binding, materialize=True, temporary_cf=temporary_cf)
    if (directory/'current.json').exists():
        return cache.refresh_delta(repository, directory, binding=binding)
    return cache.refresh(repository, config['cache_directory'], binding=binding)[1]
