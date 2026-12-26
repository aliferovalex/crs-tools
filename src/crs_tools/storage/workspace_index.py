"""Shared, immutable native and XML indexes for one workspace cache."""
from collections.abc import Mapping
from contextlib import contextmanager, closing
import hashlib
import json
import re
import sqlite3
import zlib

DATABASE = 'workspace.sqlite3'
NATIVE = 'repository-state.json'
XML = 'coverage.json'
_FORMAT = 'crs-sqlite-1'
_SECTIONS = ('objects', 'entries', 'packed_entries', 'files', 'shared_directories', 'type_owners')
_SCHEMA = (
    'CREATE TABLE snapshots (id TEXT PRIMARY KEY, header BLOB NOT NULL)',
    'CREATE TABLE blocks (id INTEGER PRIMARY KEY, hash BLOB UNIQUE NOT NULL, payload BLOB NOT NULL)',
    'CREATE TABLE parts (snapshot TEXT REFERENCES snapshots(id) ON DELETE CASCADE, '
    'section TEXT NOT NULL, bucket INTEGER NOT NULL, block INTEGER NOT NULL REFERENCES blocks(id), '
    'PRIMARY KEY(snapshot,section,bucket)) WITHOUT ROWID',
    'CREATE INDEX block_users ON parts(block)',
)


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def _location(path):
    folder = path.parent
    kind = {NATIVE: 'generations', XML: 'baselines'}[path.name]
    if folder.parent.name != kind or not re.fullmatch('[a-f0-9]{32}', folder.name):
        raise ValueError('Invalid workspace index location')
    return folder.parent.parent, kind + '/' + folder.name


@contextmanager
def _database(root, *, write=False):
    path = root / DATABASE
    if path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError('Unsafe workspace database path')
    mode = 'rwc' if write else 'ro'
    try:
        with closing(sqlite3.connect(path.absolute().as_uri()+'?mode='+mode, uri=True)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                version = db.execute('PRAGMA user_version').fetchone()[0]
                if not version and write:
                    for command in _SCHEMA:
                        db.execute(command)
                    db.execute('PRAGMA user_version=1')
                elif version != 1:
                    raise ValueError('Unsupported workspace index schema')
                yield db
    except sqlite3.Error as exc:
        raise ValueError('Workspace index database error: '+str(exc)) from exc


def _bucket(key):
    return zlib.crc32(key.encode()) & 2047


def _groups(data):
    # The partition count is independent of the number and order of records.
    for section in _SECTIONS:
        if section not in data:
            continue
        buckets = {}
        for key, value in data[section].items():
            bucket = _bucket(key)
            buckets.setdefault(bucket, {})[key] = value
        for bucket, rows in buckets.items():
            yield section, bucket, _json(rows)


def _reference(identity, header, parts):
    root = hashlib.sha256(header)
    for section, bucket, digest in sorted(parts):
        root.update(section.encode()+b'\0'+bucket.to_bytes(4,'big')+digest)
    return dict(format=_FORMAT, snapshot=identity, sha256=root.hexdigest())


def _unpack(payload):
    try:
        return zlib.decompress(payload)
    except zlib.error as exc:
        raise ValueError('Invalid workspace index block') from exc


def _update_descriptions(db, generation, rows, previous=None, removed=()):
    # This is an accelerator for one active generation. Snapshot checks remain
    # authoritative, including for databases created before these tables existed.
    db.execute('CREATE TABLE IF NOT EXISTS descriptor_generation (id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS native_descriptors '
               '(oid TEXT PRIMARY KEY, payload BLOB NOT NULL) WITHOUT ROWID')
    if db.execute('SELECT id FROM descriptor_generation').fetchone() != (previous,):
        db.execute('DELETE FROM native_descriptors')
    db.execute('DELETE FROM descriptor_generation')
    db.execute('INSERT INTO descriptor_generation VALUES (?)', (generation,))
    db.executemany('DELETE FROM native_descriptors WHERE oid=?', ((key,) for key in removed))
    db.executemany('INSERT OR REPLACE INTO native_descriptors VALUES (?,?)',
                   ((key, _json(fields)) for key, fields in rows))


def descriptions(root, generation, ids):
    if not (root / DATABASE).exists():
        return {}
    with _database(root) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='descriptor_generation'").fetchone():
            return {}
        if db.execute('SELECT id FROM descriptor_generation').fetchone() != (generation,):
            return {}
        return {oid: json.loads(row[0]) for oid in ids
                if (row := db.execute('SELECT payload FROM native_descriptors WHERE oid=?',(oid,)).fetchone())}


def remember_descriptions(root, generation, rows):
    with _database(root, write=True) as db:
        _update_descriptions(db, generation, rows, previous=generation)


def _source_digest(generation, key, payload):
    digest = hashlib.sha256((generation+'\0'+key+'\0').encode())
    digest.update(payload)
    return digest.digest()


def preparation_sources(root, generation, keys):
    """Verified native headers and sparse records for the active local generation."""
    if not (root / DATABASE).exists():
        return {}
    with _database(root) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preparation_sources'").fetchone():
            return {}
        result = {}
        for key in keys:
            row = db.execute('SELECT digest,payload FROM preparation_sources WHERE generation=? AND name=?',
                             (generation, key)).fetchone()
            if row:
                digest, payload = row
                if _source_digest(generation, key, payload) != digest:
                    raise ValueError('Cached preparation source checksum mismatch: '+key)
                result[key] = payload
        return result


def remember_sources(root, generation, sources, descriptors):
    with _database(root, write=True) as db:
        db.execute('CREATE TABLE IF NOT EXISTS preparation_sources (generation TEXT NOT NULL, '
                   'name TEXT PRIMARY KEY, digest BLOB NOT NULL, payload BLOB NOT NULL)')
        db.execute('DELETE FROM preparation_sources WHERE generation<>?', (generation,))
        db.executemany('INSERT OR REPLACE INTO preparation_sources VALUES (?,?,?,?)',
                       ((generation, key, _source_digest(generation,key,raw), raw)
                        for key, raw in sources.items()))
        if descriptors:
            _update_descriptions(db, generation, descriptors, previous=generation)


def store(path, data, *, descriptors=None, previous=None, removed=(), inline=False):
    """Commit a complete version before publishing its small, checksummed reference."""
    root, identity = _location(path)
    header = _json([dict((k,v) for k,v in data.items() if k not in _SECTIONS),
                    [k for k in _SECTIONS if k in data]])
    parts = []
    with _database(root, write=True) as db:
        if inline and data.get('kind') == 'complete-types':
            # A crash can leave a completed legacy upgrade before the pointer switch.
            existing = db.execute('SELECT header FROM snapshots WHERE id=?', (identity,)).fetchone()
            if existing:
                if existing[0] != header or _read_sections(db, root, identity, header, (), None) != data:
                    raise ValueError('Different complete type index already stored')
                parts = db.execute('SELECT p.section,p.bucket,b.hash FROM parts p JOIN blocks b '
                                   'ON b.id=p.block WHERE p.snapshot=?', (identity,))
                return _json(_reference(identity, header, parts))+b'\n'
        db.execute('INSERT INTO snapshots VALUES (?,?)', (identity, header))
        blocks = dict(db.execute('SELECT hash,id FROM blocks'))
        rows = []
        for section, bucket, raw in _groups(data):
            digest = hashlib.sha256(raw).digest()
            if digest in blocks:
                # Never publish a reference to a damaged block from another version.
                payload, = db.execute('SELECT payload FROM blocks WHERE id=?', (blocks[digest],)).fetchone()
                if _unpack(payload) != raw:
                    raise ValueError('Workspace index block checksum mismatch')
            else:
                blocks[digest] = db.execute('INSERT INTO blocks(hash,payload) VALUES (?,?)',
                                            (digest, zlib.compress(raw, 1))).lastrowid
            rows.append((identity, section, bucket, blocks[digest]))
            parts.append((section,bucket,digest))
        db.executemany('INSERT INTO parts VALUES (?,?,?,?)', rows)
        if descriptors is not None:
            _update_descriptions(db, data['generation'], descriptors, previous, removed)
        ref = _json(_reference(identity, header, parts))+b'\n'
        if not inline:
            path.write_bytes(ref)
    return ref


def _rows(bucket, digest, payload):
    block = _unpack(payload)
    if hashlib.sha256(block).digest() != digest:
        raise ValueError('Workspace index block checksum mismatch')
    rows = json.loads(block)
    if not isinstance(rows, dict) or any(_bucket(key) != bucket for key in rows):
        raise ValueError('Invalid workspace index block keys')
    return rows


class _Section(Mapping):
    """Read immutable blocks by authenticated digest. No open DB while compiling."""
    def __init__(self, root):
        self.root = root
        self.parts = {}
        self.loaded = {}

    def _load(self, db, bucket):
        digest = self.parts[bucket]
        row = db.execute('SELECT payload FROM blocks WHERE hash=?', (digest,)).fetchone()
        if row is None:
            raise ValueError('Missing workspace index block')
        self.loaded[bucket] = _rows(bucket, digest, row[0])

    def __getitem__(self, key):
        if not isinstance(key, str):
            raise KeyError(key)
        bucket = _bucket(key)
        if bucket not in self.parts:
            raise KeyError(key)
        if bucket not in self.loaded:
            with _database(self.root) as db:
                self._load(db, bucket)
        return self.loaded[bucket][key]

    def _all(self):
        if len(self.loaded) != len(self.parts):
            with _database(self.root) as db:
                for bucket in self.parts:
                    if bucket not in self.loaded:
                        self._load(db, bucket)
        return (self.loaded[bucket] for bucket in self.parts)

    def __iter__(self):
        return (key for rows in self._all() for key in rows)

    def __len__(self):
        return sum(map(len, self._all()))


def decode(path, raw, *, keyed=()):
    """Callers bind raw to the existing native pointer or XML manifest hash."""
    return resolve_reference(path, json.loads(raw), keyed=keyed)


def resolve_reference(path, ref, *, keyed=()):
    """Resolve a verified JSON document, including a legacy inline index."""
    if not isinstance(ref, dict):
        raise ValueError('Invalid workspace index')
    if 'format' not in ref:
        return ref
    root, identity = _location(path)
    if ref.get('format') != _FORMAT or ref.get('snapshot') != identity:
        raise ValueError('Invalid workspace index reference')
    with _database(root) as db:
        row = db.execute('SELECT header FROM snapshots WHERE id=?',(identity,)).fetchone()
        if not row:
            raise ValueError('Missing workspace index snapshot')
        header, = row
        return _read_sections(db, root, identity, header, keyed, ref)


def _read_sections(db, root, identity, header, keyed, ref):
    if keyed:
        keyed = (*keyed, 'type_owners')
    data, sections = json.loads(header)
    for key in sections:
        data[key] = _Section(root) if key in keyed else {}
    parts = []
    deferred = tuple(key for key in sections if key in keyed)
    payload_sql = 'b.payload'
    if deferred:
        placeholders = ','.join('?' for _ in deferred)
        payload_sql = f'CASE WHEN p.section IN ({placeholders}) THEN NULL ELSE b.payload END'
    query = (f'SELECT p.section,p.bucket,b.hash,{payload_sql} FROM parts p '
             'JOIN blocks b ON b.id=p.block WHERE p.snapshot=? ORDER BY p.section,p.bucket')
    for section, bucket, digest, payload in db.execute(query, (*deferred,identity)):
        if section not in sections or not isinstance(bucket, int) or not 0 <= bucket < 2048:
            raise ValueError('Invalid workspace index partition')
        parts.append((section, bucket, digest))
        if section in deferred:
            data[section].parts[bucket] = digest
        else:
            data[section].update(_rows(bucket, digest, payload))
    if ref is not None and _reference(identity, header, parts) != ref:
        raise ValueError('Workspace index snapshot checksum mismatch')
    return data


def retained_indexes(root, component):
    """Find a historical coverage candidate. Callers must verify each Git file and native record."""
    binding = ('repository_id', 'root_id', 'repository_version')
    with _database(root) as db:
        matches = []
        for identity, header in db.execute("SELECT id,header FROM snapshots WHERE id LIKE 'baselines/%'"):
            data, _ = json.loads(header)
            if data.get('kind') != 'complete-types' and all(data.get(k) == component[k] for k in binding):
                matches.append((identity, header))
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous retained coverage')
        identity, header = matches[0]
        coverage = _read_sections(db, root, identity, header, _SECTIONS, None)
    generation = coverage['cache_generation']
    if not re.fullmatch('[a-f0-9]{32}', generation):
        raise ValueError('Invalid native generation')
    path = root / 'generations' / generation / NATIVE
    if path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError('Unsafe native index location')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != coverage['cache_index_sha256']:
        raise ValueError('Native index differs from retained coverage')
    state = decode(path, raw, keyed=_SECTIONS)
    if state['generation'] != generation or any(state[k] != component[k] for k in (*binding, 'platform')):
        raise ValueError('Native index belongs to another snapshot')
    return coverage, state


def write_coverage(folder, data, *, inline=False):
    root = folder.parent.parent
    path = folder / XML
    # A legacy generation can be adopted without migrating its native state.
    if inline or (root / DATABASE).is_file():
        return store(path, data, inline=inline)
    else:
        raw = json.dumps(data,ensure_ascii=False,separators=(',',':')).encode() + b'\n'
        path.write_bytes(raw)
        return raw


def _release(db, identity):
    ids = db.execute('SELECT block FROM parts WHERE snapshot=?', (identity,)).fetchall()
    db.execute('DELETE FROM snapshots WHERE id=?', (identity,))
    db.executemany('DELETE FROM blocks WHERE id=? AND NOT EXISTS '
                   '(SELECT 1 FROM parts WHERE block=blocks.id)',ids)


def _generation_targets(db, candidates, current, protected):
    """Check all owners in one pass, before renaming any index pointer."""
    signatures = dict(candidates)
    if current['cache_generation'] in signatures:
        raise ValueError('active_generation')
    targets = []
    for key, header in db.execute('SELECT id,header FROM snapshots'):
        kind, _, identity = key.partition('/')
        if kind == 'generations' and identity not in signatures:
            continue
        data, _ = json.loads(header)
        generation = identity if kind == 'generations' else data.get('cache_generation')
        if generation not in signatures:
            continue
        if key == 'baselines/' + current['baseline_id'] or any(
                data[k] != current[k] for k in ('repository_id','root_id')):
            raise ValueError('unexpected_generation_binding')
        if kind == 'generations':
            if data['generation'] != generation or data['platform'] != current['platform']:
                raise ValueError('unexpected_native_binding')
            if data['repository_version'] in protected.versions:
                raise ValueError('pending_receipt')
        elif (not re.fullmatch('baselines/[a-f0-9]{32}', key)
              or data.get('cache_index_sha256') != signatures[generation]):
            raise ValueError('unexpected_coverage_binding')
        elif identity in protected.baselines:
            raise ValueError('pending_receipt')
        targets.append(key)
    return targets


def preview_generations(root, candidates, current, protected):
    """Count only compressed blocks that would lose their last reference."""
    with _database(root) as db:
        targets = set(_generation_targets(db, candidates, current, protected))
        if not targets:
            return dict(snapshots_planned=0, blocks_planned=0, sqlite_payload_bytes=0)
        db.create_function('retiring', 1, targets.__contains__)
        count, size = db.execute(
            'SELECT COUNT(*), COALESCE(SUM(length(payload)),0) FROM blocks WHERE id IN '
            '(SELECT block FROM parts GROUP BY block HAVING MIN(retiring(snapshot))=1)').fetchone()
        return dict(snapshots_planned=len(targets), blocks_planned=count, sqlite_payload_bytes=size)


@contextmanager
def release_generations(root, candidates, current, protected):
    """Rename verified pointers under one SQLite transaction, then release their blocks."""
    with _database(root, write=True) as db:
        targets = _generation_targets(db, candidates, current, protected)
        yield len(targets)
        for key in targets:
            _release(db, key)
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        ids = [(generation,) for generation, _ in candidates]
        if 'preparation_sources' in tables:
            db.executemany('DELETE FROM preparation_sources WHERE generation=?', ids)
        if 'descriptor_generation' in tables:
            if db.executemany('DELETE FROM descriptor_generation WHERE id=?', ids).rowcount:
                db.execute('DELETE FROM native_descriptors')


def release_xml(root, key):
    """Only invoked after the retired XML tree is gone. Shared blocks stay live."""
    if not (root / DATABASE).exists():
        return
    with _database(root, write=True) as db:
        _release(db, 'baselines/' + key)
