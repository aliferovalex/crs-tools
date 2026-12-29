"""Bridge to the versioned RLM Git updater. Runs only in the indexer's venv."""
from contextlib import contextmanager, nullcontext, ExitStack
from hashlib import sha256
from importlib import metadata
from functools import wraps
from time import perf_counter
import inspect
import json
from pathlib import Path
import sqlite3
import sys


def compatible(meta, plan):
    flags = ('has_calls', 'has_metadata', 'has_fts', 'has_synonyms')
    return (meta.get('base_path') == plan['root']
            and meta.get('builder_version') == meta.get('version') == '19'
            and meta.get('build_in_progress', '0') == '0'
            and meta.get('git_dirty_unreliable') == '0'
            and meta.get('git_head_commit') == plan['head']
            and meta.get('git_dirty_paths') == plan['dirty']
            and all(meta.get(flag) in ('0', '1') for flag in flags)
            and meta['has_calls'] == meta['has_metadata'] == ('0' if plan['compact'] else '1'))


def supports_delta(bsl):
    # Private hooks are independent of the public CLI minimum.
    required = ('IndexBuilder', 'get_index_db_path', 'remove_snapshot', '_GitDirtyResult')
    if getattr(bsl, 'BUILDER_VERSION', None) != 19 or not all(hasattr(bsl, key) for key in required):
        return False
    try:
        locked = inspect.signature(bsl.IndexBuilder._update_locked)
        fast = inspect.signature(bsl.IndexBuilder._update_git_fast)
    except (AttributeError, TypeError, ValueError):
        return False
    return (tuple(locked.parameters) == ('self', 'base_path', 'db_path', 'conn', 'operation')
            and tuple(fast.parameters) == ('self', 'conn', 'base_path', 'base', 'git_changed',
                                           'git_head', 'prefix', 'build_calls', 'has_metadata',
                                           'has_fts', 'has_synonyms', 'reusable_dirty'))


def _fingerprint(plan, path, tree, rows):
    identity = [plan['release'], plan['root'], tree, path, plan['extensions'][path], rows]
    return sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@contextmanager
def reuse_scans(detector, plan, report):
    """Memoize declarations only. RLM still resolves every target in the new index."""
    original = detector.find_extension_overrides
    previous = plan.get('previous_scans')
    stats = report['stats']

    def find(extension_path, object_name=None, diagnostics=None, *, main_root=None):
        path = extension_path
        if path not in plan['extensions']:
            # A removed component may still have a local directory.
            return []
        if (main_root != plan['root']
                or object_name is not None or diagnostics is not None):
            return original(path, object_name, diagnostics, main_root=main_root)
        entry = previous.get(path) if isinstance(previous, dict) else None
        rows = entry.get('rows') if isinstance(entry, dict) else None
        if (isinstance(rows, list) and entry.get('sha256') ==
                _fingerprint(plan, path, plan['previous_tree'], rows)):
            stats['reused'] += 1
        else:
            stats['scanned'] += 1
            details = {}
            rows = original(path, diagnostics=details, main_root=main_root)
            if details.get('complete') is not True:
                return rows
        report['scans'][path] = dict(rows=rows, sha256=_fingerprint(plan, path, plan['tree'], rows))
        return rows

    # Only the isolated worker sees this scoped replacement. RLM imports the
    # scanner inside _collect_extension_overrides while holding its build lock.
    detector.find_extension_overrides = find
    try:
        yield
    finally:
        detector.find_extension_overrides = original


def _scan_context(plan, report):
    if not plan.get('extensions'):
        return nullcontext()
    try:
        from rlm_tools_bsl import extension_detector
        signature = inspect.signature(extension_detector.find_extension_overrides)
    except (ImportError, AttributeError, TypeError, ValueError):
        return None
    if tuple(signature.parameters) == ('extension_path', 'object_name', 'diagnostics', 'main_root'):
        return reuse_scans(extension_detector, plan, report)
    return None


@contextmanager
def _format_context(plan, meta, details):
    """Supply the verified CF listing only for this worker's managed root."""
    listing = plan.get('listing')
    if (not listing or meta.get('source_format') != 'cf' or meta.get('has_configuration_xml') != '1'
            or meta.get('shallow_bsl_count') != str(plan.get('previous_modules', listing['modules']))):
        yield
        return
    try:
        from rlm_tools_bsl import format_detector as detector
        original = detector._detect_format_listing
        if tuple(inspect.signature(original).parameters) != ('base_path',):
            raise TypeError('Unknown format detector')
        info = detector.FormatInfo(
            primary_format=detector.SourceFormat.CF, root_path=plan['root'],
            bsl_file_count=listing['modules'], has_configuration_xml=True,
            metadata_categories_found=sorted(detector.METADATA_CATEGORIES.intersection(listing['directories'])))
    except (ImportError, AttributeError, TypeError, ValueError):
        yield
        return

    def detect(base_path):
        if base_path != plan['root']:
            return original(base_path)
        details['format_source'] = 'git'
        return info

    detector._detect_format_listing = detect
    try:
        yield
    finally:
        detector._detect_format_listing = original


_NAVIGATION = {'.xml', '.mdo', '.bsl'}


def navigation_digest(paths):
    names = sorted(p for p in paths if p.lower().endswith(tuple(_NAVIGATION)))
    return sha256('\0'.join(names).encode()).hexdigest()


@contextmanager
def _navigation_context(bsl, conn, plan, details):
    """Supply the unchanged rows from the pinned index to RLM's normal diff writer."""
    original = getattr(bsl, '_collect_file_paths', None)
    if (not plan.get('navigation') or not callable(original)
            or getattr(bsl, '_FILE_NAV_EXTENSIONS', None) != _NAVIGATION
            or not hasattr(bsl, '_SKIP_DIRS_NAV')
            or tuple(inspect.signature(original).parameters) != ('base_path',)):
        yield
        return

    def collect(base_path):
        if base_path != plan['root']:
            return original(base_path)
        rows = {r[0]:tuple(r) for r in conn.execute(
            'SELECT rel_path,extension,dir_path,filename,depth,size,mtime FROM file_paths')}
        for path in plan['paths']:
            fp = Path(base_path) / path
            ext = fp.suffix.lower()
            if ext not in _NAVIGATION:
                continue
            directory, _, filename = path.rpartition('/')
            if any(p.startswith('.') or p in bsl._SKIP_DIRS_NAV for p in path.split('/')[:-1]):
                return original(base_path)
            try:
                stat = fp.stat()
            except FileNotFoundError:
                rows.pop(path, None)
            else:
                rows[path] = (path, ext, directory, filename, path.count('/') + 1, stat.st_size, stat.st_mtime)
        if navigation_digest(rows) != plan['navigation']:
            return original(base_path)
        details['navigation'] = 'git'
        return list(rows.values())

    bsl._collect_file_paths = collect
    try:
        yield
    finally:
        bsl._collect_file_paths = original


@contextmanager
def _role_context(bsl, conn, plan, details):
    """Reuse unchanged parser outputs only. RLM still applies the full Git delta."""
    projections = plan.get('role_selectors')
    original = getattr(bsl, '_rights_file_data', None)
    if (not projections or not callable(original) or not callable(getattr(bsl, '_RoleData', None))
            or tuple(inspect.signature(original).parameters) != ('base', 'item')):
        yield
        return
    # The selective updater deletes old rows before calling the file parser.
    cached = {}
    paths = sorted(projections)

    def prior_rows(table, columns):
        rows = {}
        for start in range(0, len(paths), 500):
            batch = paths[start:start+500]
            query = f"SELECT {columns},file FROM {table} WHERE file IN ({','.join('?'*len(batch))}) ORDER BY id"
            for row in conn.execute(query, batch):
                rows.setdefault(row[-1], []).append(tuple(row))
        return rows

    try:
        flags = prior_rows('role_flags', 'role_name,set_for_new_objects')
        rights = prior_rows('role_rights', 'role_name,object_name,right_name')
        excluded = prior_rows('role_exclusions', 'role_name,object_name,right_name')
    except sqlite3.OperationalError:
        # A different schema cannot establish a complete prior projection.
        yield
        return
    for path, selectors in projections.items():
        parts = path.split('/')
        if len(parts) != 4 or parts[0] != 'Roles' or parts[2:] != ['Ext', 'Rights.xml'] or not selectors:
            continue
        if len(flags.get(path, ())) != 1 or flags[path][0][0] != parts[1]:
            continue
        granted, denied = rights.get(path, []), excluded.get(path, [])
        touched = set(selectors)
        if any(row[0] != parts[1] or row[1] in touched for row in granted + denied):
            continue
        cached[(parts[1], Path(plan['root']) / path)] = bsl._RoleData(granted, flags[path], denied)

    def read(base, item):
        if base == Path(plan['root']) and item in cached:
            details['roles_reused'] = details.get('roles_reused', 0) + 1
            return cached[item]
        return original(base, item)

    bsl._rights_file_data = read
    try:
        yield
    finally:
        bsl._rights_file_data = original


@contextmanager
def _synonym_context(bsl, conn, plan, details):
    """Use the native candidate list and worker, parsing only cache misses."""
    collect = getattr(bsl, '_collect_object_synonyms', None)
    discover = getattr(bsl, '_iter_metadata_xml_files', None)
    if (plan.get('release') != '1.53.0' or not plan.get('navigation')
            or not plan.get('compact') or not callable(collect) or not callable(discover)):
        yield
        return
    # RLM deletes the affected categories before calling its collector.
    changed = set(plan['paths'])
    categories = {name.split('/')[0] for name in changed}
    prior = {}
    try:
        rows = conn.execute('SELECT object_name, category, synonym, file FROM object_synonyms').fetchall()
    except sqlite3.OperationalError:
        yield
        return
    for row in rows:
        if row[1] in categories and row[3] not in changed:
            key = row[1], row[0], row[3]
            if key in prior:
                yield
                return
            prior[key] = tuple(row)
    del rows

    def scoped(base_path, *, categories=None, _status=None):
        if base_path != plan['root'] or not categories or _status is not None:
            return collect(base_path, categories=categories, _status=_status)
        candidates = discover(base_path, categories=categories)
        missing = [key for key in candidates if key not in prior]
        if len(missing) == len(candidates):
            return collect(base_path, categories=categories)
        details.update(synonym_candidates=len(candidates), synonyms_reused=len(candidates)-len(missing))
        def selected(path, **kwargs):
            if path == base_path and kwargs == {'categories': categories}:
                return missing
            return discover(path, **kwargs)
        bsl._iter_metadata_xml_files = selected
        try:
            rows = collect(base_path, categories=categories)
        finally:
            bsl._iter_metadata_xml_files = discover
        prior.update(((r[1], r[0], r[3]), r) for r in rows)
        return [prior[key] for key in candidates if key in prior]

    bsl._collect_object_synonyms = scoped
    try:
        yield
    finally:
        bsl._collect_object_synonyms = collect


@contextmanager
def _measure(details, key):
    start = perf_counter()
    try:
        yield
    finally:
        seconds = details['seconds']
        seconds[key] = round(seconds.get(key, 0) + (perf_counter() - start), 4)


@contextmanager
def _timed_hook(owner, name, key, details):
    original = getattr(owner, name, None)
    if not callable(original):
        yield
        return

    @wraps(original)
    def run(*args, **kwargs):
        with _measure(details, key):
            result = original(*args, **kwargs)
        if key == 'bsl':
            details['parsed_modules'] = len(result)
        return result
    setattr(owner, name, run)
    try:
        yield
    finally:
        setattr(owner, name, original)


@contextmanager
def _profile(bsl, details):
    """Time disjoint phases inside this isolated index worker only."""
    with ExitStack() as stack:
        for name, key in (('_parse_bsl_files', 'bsl'), ('_known_register_names', 'registers'),
                          ('_collect_metadata_tables', 'metadata'), ('_insert_metadata_tables_selective', 'metadata_sql'),
                          ('_parse_configuration_meta', 'configuration'), ('_collect_object_synonyms', 'synonyms'),
                          ('_refresh_rights_selective', 'rights'), ('_collect_role_data', 'roles_full'),
                          ('_collect_file_paths', 'navigation'), ('_apply_file_paths', 'paths_sql'),
                          ('_collect_extension_overrides', 'overrides')):
            stack.enter_context(_timed_hook(bsl, name, key, details))
        yield


def _common_exports(conn, paths):
    """Prove the contribution to RLM's casefolded common-module resolver."""
    expected = {}
    for path in paths:
        if path == 'ConfigDumpInfo.xml':
            continue
        parts = path.split('/')
        if (len(parts) != 4 or parts[0] != 'CommonModules' or parts[2:] != ['Ext', 'Module.bsl']
                or not parts[1] or parts[1].casefold() in expected):
            return None
        expected[parts[1].casefold()] = path
    targets = {}
    for mid, path, name in conn.execute(
            "SELECT id,rel_path,object_name FROM modules WHERE category='CommonModules' AND module_type='Module'"):
        key = name.casefold() if name else None
        if key not in expected:
            continue
        if key in targets or expected[key] != path:
            return None
        exports = set()
        for (method,) in conn.execute('SELECT name FROM methods WHERE module_id=? AND is_export=1', (mid,)):
            if not method or method.casefold() in exports:
                return None
            exports.add(method.casefold())
        targets[key] = (path, exports)
    return targets if targets.keys() == expected.keys() else None


def _maintain(bsl, conn, plan):
    stats_present = getattr(bsl, '_planner_stats_present', None)
    if ((plan['counts']['changed'] == len(plan['paths']) or 'previous_modules' in plan)
            and sqlite3.sqlite_version_info >= (3, 46, 0)
            and callable(stats_present) and stats_present(conn)):
        conn.execute('PRAGMA optimize').fetchall()
        return 'optimize'
    conn.execute('ANALYZE')
    return 'analyze'


def _refresh_overrides(bsl, conn, plan, report):
    """Finish the same transaction if the Git updater skipped override discovery."""
    already_scanned = any(report.get('stats', {}).values())
    if not already_scanned:
        rows = bsl._collect_extension_overrides(plan['root'], conn) if plan['extensions'] else []
    # The collector tolerates discovery and read errors. Never replace a complete
    # publication with partial results, even for an extension with no overrides.
    if report['scans'].keys() != plan['extensions'].keys():
        raise ValueError('Incomplete RLM extension scan')
    if already_scanned:
        return
    conn.execute('DELETE FROM extension_overrides')
    conn.executemany(bsl._EXTENSION_OVERRIDES_INSERT, rows)
    conn.executemany('INSERT OR REPLACE INTO index_meta(key,value) VALUES (?,?)', [
        ('extension_overrides_count', str(len(rows))),
        ('has_extension_overrides', '1' if rows else '0'),
    ])
    if not plan.get('paths'):
        conn.executemany('INSERT OR REPLACE INTO index_meta(key,value) VALUES (?,?)', [
            ('git_head_commit', plan['commit']), ('git_dirty_paths', '[]')])
    if conn.execute('SELECT count(*) FROM extension_overrides').fetchone()[0] != len(rows):
        raise ValueError('Unexpected RLM override count')


def receipt(conn, token):
    """Bind the exact overrides and actual counts to this worker transaction."""
    digest = sha256()
    count = 0
    for row in conn.execute('SELECT * FROM extension_overrides ORDER BY rowid'):
        digest.update(json.dumps(tuple(row), separators=(',', ':')).encode())
        count += 1
    modules = conn.execute('SELECT count(*) FROM modules').fetchone()[0]
    methods = conn.execute('SELECT count(*) FROM methods').fetchone()[0]
    return json.dumps([token, modules, methods, count, digest.hexdigest()])


def update(bsl, plan):
    if not supports_delta(bsl) or bsl.get_index_db_path(plan['root']).resolve() != Path(plan['database']):
        return False

    details = dict(format_source='rlm', seconds={})
    report = dict(scans={}, stats=dict(scanned=0, reused=0), delta=details)
    scans = _scan_context(plan, report)
    only_extensions = not plan['paths']
    refresh = only_extensions or plan.get('extensions_changed', False)
    if refresh:
        if (scans is None or 'extensions' not in plan
                or not callable(getattr(bsl, '_collect_extension_overrides', None))
                or not isinstance(getattr(bsl, '_EXTENSION_OVERRIDES_INSERT', None), str)):
            return False
    if only_extensions:
        if plan['previous_tree'] != plan['tree']:
            return False
        details.update(format_source='unchanged', sqlite='unchanged', overrides_only=True)

    class Builder(bsl.IndexBuilder):
        original_exports = None

        def _reresolve_qualified_callers(self, *args, **kwargs):
            before = self.original_exports
            if before and not kwargs and len(args) == 3 and args[2] == set() and args[1] == before.keys():
                with _measure(details, 'exports'):
                    unchanged = before == _common_exports(args[0], plan['paths'])
                if unchanged:
                    details['callers'] = 'unchanged_exports'
                    return 0
            details['callers'] = 'rlm'
            with _measure(details, 'callers'):
                return super()._reresolve_qualified_callers(*args, **kwargs)

        def _refresh_call_resolution_stats(self, *args, **kwargs):
            with _measure(details, 'call_stats'):
                return super()._refresh_call_resolution_stats(*args, **kwargs)

        def _update_locked(self, base_path, db_path, conn, operation=None):
            # IndexBuilder.update owns the build lock and connection. Decline
            # only BEFORE invalidating snapshots or writing to the database.
            meta = dict(conn.execute('SELECT key,value FROM index_meta'))
            if not compatible(meta, plan):
                return False
            conn.row_factory = sqlite3.Row
            bsl.remove_snapshot(db_path)
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
            with (scans or nullcontext(), _format_context(plan, meta, details),
                  _navigation_context(bsl, conn, plan, details), _role_context(bsl, conn, plan, details),
                  (_synonym_context(bsl, conn, plan, details) if meta['has_synonyms'] == '1' else nullcontext()),
                  _profile(bsl, details)):
                if only_extensions:
                    counts = dict(added=0, changed=0, removed=0)
                else:
                    module_delta = (plan.get('module_delta') and plan['release'] == '1.53.0'
                                    and meta.get('source_format') == 'cf'
                                    and meta.get('has_configuration_xml') == '1')
                    metadata = meta['has_metadata'] == '1'
                    if module_delta and metadata and 'ConfigDumpInfo.xml' in plan['paths']:
                        metadata = False
                        details['metadata'] = 'inventory_only'
                    if (module_delta and meta['has_calls'] == '1'
                            and meta.get('qualified_callers_reresolved') == '1'):
                        with _measure(details, 'exports'):
                            self.original_exports = _common_exports(conn, plan['paths'])
                    counts = self._update_git_fast(
                        conn, base_path, Path(base_path), set(plan['paths']), plan['commit'], 'src/cf',
                        meta['has_calls'] == '1', metadata,
                        meta['has_fts'] == '1', meta['has_synonyms'] == '1', bsl._GitDirtyResult(set()))
                if refresh:
                    _refresh_overrides(bsl, conn, plan, report)
            result = dict(conn.execute('SELECT key,value FROM index_meta'))
            if (counts != plan['counts'] or result.get('git_head_commit') != plan['commit']
                    or result.get('git_dirty_unreliable') != '0' or json.loads(result['git_dirty_paths']) != []):
                raise ValueError('Unexpected RLM delta result')
            if plan.get('receipt') and conn.in_transaction and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='extension_overrides'").fetchone():
                proof = receipt(conn, plan['receipt'])
                conn.execute("INSERT OR REPLACE INTO index_meta(key,value) VALUES ('crs_publication',?)",
                             (proof,))
                report['confirmed'] = True
            with _measure(details, 'commit'):
                conn.commit()
            if not only_extensions:
                with _measure(details, 'sqlite'):
                    details['sqlite'] = _maintain(bsl, conn, plan)
                details['modules'] = counts
            return report

    start = perf_counter()
    with _timed_hook(getattr(bsl, '_BuildLock', None), 'acquire', 'lock', details):
        result = Builder().update(plan['root'])
    details['worker_seconds'] = round(perf_counter() - start, 4)
    details['seconds']['other'] = max(0, round(details['worker_seconds'] - sum(details['seconds'].values()), 4))
    return result


def main():
    plan = json.load(sys.stdin.buffer)
    try:
        if metadata.version('rlm-tools-bsl').partition('+')[0] != plan['release']:
            return False
        from rlm_tools_bsl import bsl_index
    except (metadata.PackageNotFoundError, ImportError):
        return False
    return update(bsl_index, plan)


if __name__ == '__main__':
    result = main()
    if not result:
        sys.exit(78)
    print(json.dumps(result, separators=(',', ':')))
