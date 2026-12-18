"""Local SQLite maintenance. Only the two CRS-managed database formats are eligible."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from crs_tools.workspace.maintenance import generation_retention
from crs_tools.cache import repository_cache
from crs_tools.cache import shared_native
from crs_tools.storage import workspace_index


def location(settings, kind):
    if kind == 'workspace':
        return Path(settings['cache_directory']) / workspace_index.DATABASE
    if kind == 'native':
        return Path(settings['shared_native_directory']) / shared_native.DATABASE
    raise ValueError('unknown_database')


def _open(path, write):
    generation_retention._physical(path)
    for suffix in ('-wal','-shm','-journal'):
        side = path.with_name(path.name + suffix)
        if side.exists() or side.is_symlink():
            generation_retention._physical(side)
            raise ValueError('database_in_use')
    # Even a read-only SQLite connection can create -wal and -shm files.
    with path.open('rb') as stream:
        if stream.read(20)[18:20] == b'\x02\x02':
            raise ValueError('unsupported_journal_mode')
    return sqlite3.connect(path.as_uri() + ('?mode=rw' if write else '?mode=ro'),
                           uri=True, isolation_level=None, timeout=0)


def _inspect(db, path, kind):
    required = workspace_index._SCHEMA if kind == 'workspace' else shared_native._SCHEMA
    sql = {s for s, in db.execute('SELECT sql FROM sqlite_master')}
    if db.execute('PRAGMA user_version').fetchone()[0] != 1 or not set(required) <= sql:
        raise ValueError('unknown_database_schema')
    size, pages, free = (db.execute('PRAGMA '+name).fetchone()[0]
                         for name in ('page_size','page_count','freelist_count'))
    return dict(database=kind, file_bytes=path.stat().st_size, page_size=size, pages=pages,
                free_pages=free, reusable_bytes=size*free,
                snapshots=db.execute('SELECT count(*) FROM snapshots').fetchone()[0])


def inspect(path, kind):
    try:
        with closing(_open(path, False)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('BEGIN')
            return dict(status='ready', **_inspect(db, path, kind))
    except FileNotFoundError:
        return dict(database=kind, status='missing')
    except (sqlite3.Error, OSError, ValueError):
        return dict(database=kind, status='unavailable')


def _check(db):
    if (db.execute('PRAGMA quick_check').fetchall() != [('ok',)]
            or db.execute('PRAGMA foreign_key_check').fetchone() is not None):
        raise ValueError('database_integrity_failed')


def _space(path, size):
    # SQLite can create both a temporary copy and a rollback journal.
    temp = Path(tempfile.gettempdir())
    required = 2 * size
    available = min(shutil.disk_usage(path.parent).free, shutil.disk_usage(temp).free)
    return dict(required_bytes=required, available_bytes=available, sufficient=available >= required)


def compact(settings, kind, expected=None):
    path = location(settings, kind).absolute()
    apply = expected is not None
    with closing(_open(path, apply)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
            raise ValueError('unsupported_journal_mode')
        if apply:
            # Keep SQLite's own exclusive lock across COMMIT, VACUUM and verification.
            if db.execute('PRAGMA locking_mode=EXCLUSIVE').fetchone()[0] != 'exclusive':
                raise ValueError('exclusive_lock_unavailable')
            db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN EXCLUSIVE' if apply else 'BEGIN')
        before = _inspect(db, path, kind)
        proof = [str(path), repository_cache.cf_stamp(path), before]
        token = hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()
        if apply and token != expected:
            raise ValueError('compact_plan_changed')
        result = dict(before=before, database=kind, shared=kind=='native')
        if not before['free_pages']:
            return dict(result, status='unchanged', bytes_released=0)
        space = _space(path, before['file_bytes'])
        if not apply:
            return dict(result, status='preview', plan_sha256=token, **space)
        if not space['sufficient']:
            raise ValueError('insufficient_disk_space')
        _check(db)
        db.commit()
        db.execute('VACUUM')
        _check(db)
        after = _inspect(db, path, kind)
        if before['snapshots'] != after['snapshots']:
            raise ValueError('snapshot_count_changed')
        return dict(result, status='compacted', after=after,
                    bytes_released=before['file_bytes']-after['file_bytes'])
