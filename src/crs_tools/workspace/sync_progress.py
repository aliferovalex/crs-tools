"""Cross-process synchronization metrics. No repository reads or checkout traversal."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
import re
import sqlite3
from time import perf_counter as monotonic

from crs_tools.changes import preparation_journal as journal
from crs_tools.repository import file_exchange
from crs_tools.workspace import timing


_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError)
_HISTORY = 5
_SCHEMA = """CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, action TEXT, pid INTEGER, born INTEGER,
    status TEXT, updated TEXT, payload TEXT)"""


def _now():
    return datetime.now(timezone.utc)


def _stage(name):
    # Dynamic stages end with the component path, recorded separately.
    return name.partition('.src/')[0]


def _live(pid, born):
    if born is None:
        return 'unknown'
    try:
        return 'running' if journal.alive(dict(pid=pid, born=born)) else 'interrupted'
    except _ERRORS:
        return 'unknown'


class Monitor:
    def __init__(self, path, report, components):
        self.path = path
        self.report = report
        self.components = components
        self.db = None
        self.owner = None
        self.received = 0
        self.started = self.tick = monotonic()
        self.frame = ('other', None, self.tick)
        self.totals = {}
        self.data = dict(started_at=_now().isoformat(), temporary_cf_contexts=0,
                         total_versions=None, prepared_versions=0, restored_versions=0, attempt=0)

    def plan(self, rows, mode):
        targets = {}
        for row in rows:
            if row['action'] == 'reuse':
                continue
            count = 1
            if mode == 'per_revision' and row['action'] == 'refresh':
                count = row['number'] - row['previous_number']
            targets[row['path']] = dict(timing.component_numbers(row), total_versions=count, prepared_versions=0)
        total = sum(t['total_versions'] for t in targets.values())
        self.data.update(targets=targets, total_versions=total, prepared_versions=0, restored_versions=0,
                         attempt=self.data['attempt'] + 1, commit_mode=mode)

    def prepared(self, row, restored):
        target = self.data.get('targets', {}).get(row['path'])
        if target is None:
            return
        target['prepared_versions'] += 1
        self.data['prepared_versions'] += 1
        self.data['restored_versions'] += int(restored)
        # Publishing the final tree may be slow even after all versions are prepared.
        self._record(self.frame)

    @contextmanager
    def stage(self, name, component):
        previous = self.frame
        name = _stage(name)
        if name in ('history.context', 'native.context'):
            self.data['temporary_cf_contexts'] += 1
        self._record((name, component or previous[1], monotonic()))
        try:
            yield
        finally:
            self._record(previous)

    def _receive(self, size):
        self.received += size
        # A long response can span many minutes without a stage transition.
        if monotonic() - self.tick >= 1:
            self._record(self.frame)

    def _record(self, frame, status='running'):
        now = monotonic()
        prior = self.frame[0]
        self.totals[prior] = self.totals.get(prior, 0) + now - self.tick
        self.tick = now
        self.frame = frame
        name, row, entered = frame
        values = dict(self.data, received_bytes=self.received, elapsed_seconds=round(now-self.started, 3),
                      stages_seconds={k:round(v, 3) for k,v in self.totals.items()})
        if status == 'running':
            values.update(stage=name, stage_seconds=round(now-entered, 3))
        else:
            row = self.report
            if 'stage' in row:
                values['stage'] = _stage(row['stage'])
        if row:
            path = row.get('path') or row.get('component')
            if path in self.components:
                values.update(component=path, **timing.component_numbers(row))
        try:
            self._save(status, values)
        except _ERRORS:
            # Telemetry must not turn a verified publication into a failure.
            pass

    def _save(self, status, values):
        if self.db is None:
            # Git.initialize must own creation of the bare repository.
            if (not self.path.parent.is_dir() or self.path.is_symlink()
                    or self.path.exists() and self.path.stat().st_nlink != 1):
                return
            self.owner = journal.process_identity(os.getpid()) or {}
            db = sqlite3.connect(self.path, timeout=0.015)
            try:
                # Disposable telemetry only. Keep the rollback journal, avoid a disk
                # flush per stage. The durable last_sync report is written separately.
                db.execute('PRAGMA journal_mode=PERSIST')
                db.execute('PRAGMA synchronous=OFF')
                db.execute(_SCHEMA)
            except sqlite3.Error:
                db.close()
                raise
            self.db = db
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?)',
                            (self.report['operation_id'], self.report['action'], os.getpid(),
                             self.owner.get('born'), status, _now().isoformat(), json.dumps(values)))
            if status != 'running':
                for key, pid, born in self.db.execute("SELECT id,pid,born FROM runs WHERE status='running'").fetchall():
                    if _live(pid, born) == 'interrupted':
                        self.db.execute("UPDATE runs SET status='interrupted' WHERE id=?", (key,))
                self.db.execute("""DELETE FROM runs WHERE id IN (SELECT id FROM runs
                    WHERE status!='running' ORDER BY updated DESC,rowid DESC LIMIT -1 OFFSET ?)""", (_HISTORY,))

    @contextmanager
    def track(self):
        token = file_exchange.received_counter.set(self._receive)
        try:
            self._record(self.frame)
            with timing.observe(self):
                yield
        finally:
            file_exchange.received_counter.reset(token)
            self._record(self.frame, self.report['status'])
            if self.db is not None:
                self.db.close()


def _decode(record, components, last):
    key, action, pid, born, status, updated, raw = record
    values = json.loads(raw)
    counters = {'temporary_cf_contexts','prepared_versions','restored_versions','attempt','received_bytes',
                'total_versions','number','previous_number','stage_seconds','elapsed_seconds'}
    if (not re.fullmatch('[a-f0-9]{32}', key) or action not in ('workspace.init','workspace.sync')
            or status not in ('running','ready','failed','interrupted')
            or not isinstance(values, dict) or values.keys() - counters - {
                'started_at','stage','component','stages_seconds','commit_mode','targets'}
            or values.get('commit_mode') not in (None,'combined','per_revision')
            or any(values[k] is not None and not isinstance(values[k], (int,float)) for k in counters & values.keys())
            or not isinstance(values['stages_seconds'],dict)
            or any(not re.fullmatch('[a-zA-Z0-9_.-]{1,80}', k) or not isinstance(v,(int,float))
                   for k,v in values['stages_seconds'].items())
            or not re.fullmatch('[a-zA-Z0-9_.-]{1,80}', values.get('stage','other'))):
        raise ValueError('Invalid progress snapshot')
    targets = values.get('targets', {})
    if not isinstance(targets, dict):
        raise ValueError('Invalid progress targets')
    for target in targets.values():
        if (not isinstance(target, dict) or target.keys() != {
                'number','previous_number','total_versions','prepared_versions'}
                or any(n is not None and type(n) is not int for n in target.values())):
            raise ValueError('Invalid version range')
    if 'targets' in values:
        values['targets'] = {k:v for k,v in targets.items() if k in components}
    if 'component' in values and values['component'] not in components:
        values.pop('component')
    datetime.fromisoformat(values['started_at'])
    stamp = datetime.fromisoformat(updated)
    if status == 'running':
        if last and last.get('operation_id') == key:
            status = last['status']
        else:
            status = _live(pid, born)
        if status == 'running':
            since = max(0, (_now()-stamp).total_seconds())
            for field in ('elapsed_seconds','stage_seconds'):
                values[field] = round(values[field]+since, 3)
    return dict(values, operation_id=key, action=action, status=status, updated_at=updated)


def read(path, components, last):
    result = dict(sync_progress=[], sync_history=[], monitoring='available')
    try:
        if path.is_symlink() or path.exists() and path.stat().st_nlink != 1:
            raise ValueError
        if not path.exists():
            return result
        with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro', uri=True, timeout=0.1)) as db:
            rows = db.execute('SELECT id,action,pid,born,status,updated,payload FROM runs ORDER BY updated DESC,rowid DESC')
            for record in rows:
                item = _decode(record, components, last)
                if item['status'] in ('running','unknown'):
                    result['sync_progress'].append(item)
                elif len(result['sync_history']) < _HISTORY:
                    result['sync_history'].append(item)
        return result
    except _ERRORS:
        return dict(sync_progress=[], sync_history=[], monitoring='unavailable')
