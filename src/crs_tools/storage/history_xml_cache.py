"""Persistent local cache of complete sides of a readable history comparison."""
import base64
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3

from crs_tools.runtime import resource_limits as limits


SCHEMA = 1
BUDGET = 256 * limits.MiB
ENVIRONMENT = 'CRS_HISTORY_XML_CACHE'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def exporter_digest():
    package = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted(package.rglob('*')):
        if path.suffix in ('.py', '.json') and path.is_file():
            digest.update(encoded([path.relative_to(package).as_posix(), limits.file_digest(path)]))
    return digest.hexdigest()


class Cache:
    @classmethod
    def configured(cls, executable, platform, oid):
        setting = os.environ.get(ENVIRONMENT)
        if not setting:
            return None
        directory = Path(setting)
        if not directory.is_absolute():
            raise ValueError(ENVIRONMENT + ' must be an absolute directory')
        try:
            directory = directory.resolve()
            directory.mkdir(parents=True, exist_ok=True)
            key = [SCHEMA, str(executable), limits.file_digest(executable), exporter_digest(),
                   platform, oid, limits.overrides()]
            target = directory / 'history-xml-v1.sqlite3'
            if not target.is_symlink():
                return cls(target, encoded(key))
        except OSError:
            pass
        return None

    def __init__(self, path, prefix):
        self.path = path
        self.prefix = prefix

    def connection(self):
        return closing(sqlite3.connect(self.path, timeout=0.25))

    def key(self, source):
        digest = sha256(self.prefix)
        encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        for chunk in encoder.iterencode(source):
            digest.update(chunk.encode('utf-8'))
        return digest.hexdigest()

    def checksum(self, key, payload):
        digest = sha256(self.prefix + key.encode('ascii'))
        digest.update(payload)
        return digest.hexdigest()

    def read(self, key):
        try:
            with self.connection() as db:
                row = db.execute('SELECT payload, checksum FROM exports WHERE id=? AND length(payload)<=?',
                                 (key, BUDGET)).fetchone()
            if row is None or self.checksum(key, row[0]) != row[1]:
                return None
            items = json.loads(row[0])
            if not isinstance(items, dict) or not items or len(items) > limits.get('export_files'):
                return None
            result = {}
            total = 0
            for name, text in items.items():
                path = PurePosixPath(name)
                if not name or path.is_absolute() or '\\' in name or ':' in name or '..' in path.parts or path.as_posix() != name:
                    return None
                raw = base64.b64decode(text, validate=True)
                total += len(raw)
                if len(raw) > limits.get('record_bytes') or total > limits.get('storage_bytes'):
                    return None
                result[name] = raw
            return result
        except (ValueError, TypeError, OSError, sqlite3.Error):
            return None

    def write(self, key, files):
        if not files or len(files) > limits.get('export_files') or sum(len(raw) for raw in files.values()) > BUDGET * 3 // 4:
            return
        payload = encoded({name: base64.b64encode(raw).decode('ascii') for name, raw in files.items()})
        if len(payload) > BUDGET:
            return
        checksum = self.checksum(key, payload)
        try:
            with self.connection() as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS exports (id TEXT PRIMARY KEY, payload BLOB NOT NULL, checksum TEXT NOT NULL)')
                db.execute('INSERT OR REPLACE INTO exports VALUES (?, ?, ?)', (key, payload, checksum))
                size = db.execute('SELECT sum(length(payload)) FROM exports').fetchone()[0]
                if size > BUDGET:
                    rows = db.execute('SELECT rowid, length(payload) FROM exports ORDER BY rowid')
                    retired = []
                    for rowid, length in rows:
                        if size <= BUDGET:
                            break
                        retired.append((rowid,))
                        size -= length
                    db.executemany('DELETE FROM exports WHERE rowid=?', retired)
        except (OSError, sqlite3.Error):
            pass

    def use(self, source, export):
        try:
            key = self.key(source)
        except (ValueError, TypeError):
            return export()
        saved = self.read(key)
        if saved is not None:
            return saved
        files = export()
        self.write(key, files)
        return files
