"""Independent proofs for a pending file projection and the RLM transaction."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from crs_tools.workspace import environment_snapshot as snapshot, git_baseline, rlm_delta


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def token(state):
    fields = ('attempt', 'commit', 'tree', 'index_sha256', 'baseline_id', 'root_id',
              'repository_id', 'repository_version', 'profile', 'release', 'extension_trees')
    return _digest([state.get(k) for k in fields])


def remember(old):
    """Retain a binding, never another inventory or copies of override rows."""
    if not old:
        return None
    if old.get('status') != 'ready':
        return old.get('previous_index')
    if not all(old.get(k) for k in ('index_file', 'profile', 'tree', 'commit', 'counts', 'index_sha256')):
        return None
    bound = {k:v for k,v in old.items() if k not in ('files','override_scans','previous_index')}
    return dict(binding=bound, checksum=_digest(bound))


def confirmed(db, root, state):
    if not state.get('attempt') or not db.is_file():
        return False
    try:
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
            conn.execute('PRAGMA trusted_schema=OFF')
            conn.execute('BEGIN')
            meta = dict(conn.execute('SELECT key,value FROM index_meta'))
            plan = dict(root=str(root), head=state['commit'], dirty='[]', compact=state['profile']['compact'])
            return (rlm_delta.compatible(meta, plan) and meta.get('crs_publication') ==
                    rlm_delta.receipt(conn, token(state)))
    except (sqlite3.Error, KeyError, TypeError, ValueError):
        return False


def previous(saved, source, state, files, root, plan_for):
    """Derive previous file identities from the verified Git delta on retry only."""
    if not saved or not isinstance(source, git_baseline.Source):
        return None
    try:
        old = saved['binding']
        if (_digest(old) != saved['checksum'] or old['status'] != 'ready'
                or any(old[k] != state[k] for k in ('root_id','repository_id','profile'))
                or old.get('release') != state.get('release')):
            return None
        db = Path(old['index_file']).resolve()
        if not db.is_file() or Path(old['profile']['index_directory']).resolve() not in db.parents:
            return None
        if old.get('managed') and not confirmed(db, root, old):
            return None
        tree = git_baseline.Tree(source.git, old['tree'])
        previous_files = tree.inventory_after(state['tree'], files)
        if snapshot.index_hash(previous_files) != old['index_sha256']:
            return None
        old = dict(old, files={k:v['sha256'] for k,v in previous_files.items()})
        changed = source.changed(old['tree'])
        plan = plan_for(source, old, state, db, root, changed)
        if not plan:
            return None
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
            conn.execute('PRAGMA trusted_schema=OFF')
            meta = dict(conn.execute('SELECT key,value FROM index_meta'))
            if not rlm_delta.compatible(meta, plan):
                return None
            if not old.get('managed') and (old.get('extension_trees') or state.get('extension_trees')):
                # A CLI build has no transactional CFE proof. The worker must
                # rediscover every target extension even for a CF-only delta.
                old['rescan'] = True
        return old, changed
    except (sqlite3.Error, OSError, KeyError, TypeError, ValueError):
        return None
