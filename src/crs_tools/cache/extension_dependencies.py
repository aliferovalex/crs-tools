"""Version-bound dependency facts for reference exports of revision 6 extensions."""
from collections import defaultdict
import hashlib
import json
import re

from crs_tools.formats import native_metadata as native
from crs_tools.metadata import metadata_identifiers

FORMAT = 1
_UUID = rb'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
_IDS = re.compile(_UUID, re.I)
_CHILD = re.compile(rb'\{[01],\s*0,\s*('+_UUID+rb')\s*\}\s*,\s*"', re.I)
_PREFIX = re.compile(rb'^\{\d+,\s*\{\d+,\s*((?:'+_UUID+rb',\s*)+)', re.I)
_SCHEMA = """CREATE TABLE IF NOT EXISTS cfe_dependencies (
    env TEXT NOT NULL REFERENCES snapshots(env) ON DELETE CASCADE,
    name TEXT NOT NULL, wire TEXT NOT NULL, decoded TEXT NOT NULL,
    owner TEXT NOT NULL, parent TEXT NOT NULL, class TEXT NOT NULL, facts BLOB NOT NULL,
    PRIMARY KEY(env,name)) WITHOUT ROWID"""


def _ids(values):
    return sorted({v.decode('ascii').lower() for v in values} - {native.ZERO})


def extract(raw, body):
    """Collect candidates, never use a UUID match to authorize a reference."""
    refs = _ids(_IDS.findall(raw))
    nested = _ids(_CHILD.findall(raw)) if body else []
    prefix = _PREFIX.match(raw.removeprefix(b'\xef\xbb\xbf')) if body else None
    types = _ids(_IDS.findall(prefix[1])) if prefix else []
    return json.dumps([refs, nested, types], separators=(',', ':')).encode('ascii')


def _rows(db, env):
    return db.execute('SELECT name,wire,decoded,owner,parent,class,facts FROM cfe_dependencies '
                      'WHERE env=? ORDER BY name', (env,))


def _digest(rows):
    proof = hashlib.sha256()
    for row in rows:
        proof.update(json.dumps(row[:-1], separators=(',', ':')).encode())
        proof.update(hashlib.sha256(row[-1]).digest())
    return proof.hexdigest()


def read(db, env, state):
    info = state['objects'].get('dependencies')
    if not info or info['format'] != FORMAT:
        return None
    rows = list(_rows(db, env))
    if _digest(rows) != info['sha256']:
        raise ValueError('CFE dependency index checksum mismatch')
    return {name:row for name,*row in rows}


def update(db, env, prior, verified, storage, entries):
    """Only decode added or changed payloads. Resolve edges against the new set at read time."""
    db.execute(_SCHEMA)
    old = read(db, env, prior) if prior else None
    if old is None:
        db.execute('DELETE FROM cfe_dependencies WHERE env=?', (env,))
        old = {}
    removed = old.keys() - verified.records.keys()
    db.executemany('DELETE FROM cfe_dependencies WHERE env=? AND name=?', ((env,k) for k in removed))
    changed = []
    scanned = 0

    def add(name, wire, body):
        nonlocal scanned
        row = verified.records[name]
        identity = [wire, entries[wire], row['object_id'], row['parent_id'], row['class_id']]
        previous = old.get(name)
        if previous and previous[:-1] == identity:
            return
        if previous and previous[1] == entries[wire]:
            facts = previous[-1]
        else:
            facts = extract(native.inflate(storage[wire]), body)
            scanned += 1
        changed.append((env, name, *identity, facts))

    try:
        for oid, _, body, streams in verified.index.select(None):
            add(oid, body, True)
            for name, wire in streams.items():
                add(name, wire, False)
    except native.OversizedNativeRecord:
        # A file-backed archive may exceed the in-memory decoder's per-record limit.
        db.execute('DELETE FROM cfe_dependencies WHERE env=?', (env,))
        return None
    db.executemany('INSERT OR REPLACE INTO cfe_dependencies VALUES (?,?,?,?,?,?,?,?)', changed)
    return dict(format=FORMAT, sha256=_digest(_rows(db, env)), scanned=scanned,
                written=len(changed), removed=len(removed))


def select(rows, root, keys):
    """Follow stored objects and nested IDs transitively, type candidates only for requested streams."""
    bodies = {k for k in rows if '.' not in k}
    if root not in bodies or not keys or not keys <= rows.keys() or root in keys:
        return None
    refs, parents = {}, {}
    nested, types, records = defaultdict(set), defaultdict(set), defaultdict(set)
    pending = set()
    language = metadata_identifiers.class_id('Language')
    for name, (_, _, owner, parent, cls, facts) in rows.items():
        if owner not in bodies:
            return None
        links, children, generated = json.loads(facts)
        refs[name] = links
        records[owner].add(name)
        if name in bodies:
            if owner != name or (name != root and parent not in bodies):
                return None
            parents[name] = parent
            if cls == language and parent == root:
                pending.add(name)
            for identity in children:
                nested[identity].add(name)
            for identity in generated:
                types[identity].add(name)
    for name in keys:
        owner = rows[name][2]
        if owner == root or name.partition('.')[0] != owner:
            return None
        pending.add(owner)
    keep = {root}
    while pending:
        owner = pending.pop()
        if owner in keep:
            continue
        seen = set()
        while owner != root:
            if owner in seen:
                return None
            seen.add(owner)
            if owner not in keep:
                keep.add(owner)
                for name in records[owner]:
                    for value in refs[name]:
                        if value in bodies:
                            pending.add(value)
                        pending.update(nested.get(value, ()))
                        if name in keys:
                            pending.update(types.get(value, ()))
            owner = parents[owner]
    selected = {root}
    for owner in keep - {root}:
        selected.update(records[owner])
    return selected
