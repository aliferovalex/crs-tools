"""Commit-scoped diagnostic results and comparisons for one environment."""
from collections import Counter, defaultdict
from contextlib import closing
import json
from itertools import zip_longest
from pathlib import Path
import re
import sqlite3
import subprocess
from time import monotonic
from xml.etree import ElementTree
from zipfile import BadZipFile

from crs_tools.workspace import diagnostic_analysis as analysis
from crs_tools.workspace import diagnostic_catalog as catalog
from crs_tools.workspace import diagnostic_groups as groups
from crs_tools.workspace import diagnostic_support as support
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace.git_repository import Git


ERRORS = (OSError, sqlite3.Error, subprocess.SubprocessError, BadZipFile, ValueError, TypeError,
          KeyError, AttributeError, IndexError, ElementTree.ParseError)
SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
  fingerprint TEXT PRIMARY KEY, analyzer TEXT NOT NULL, results TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations (
  revision TEXT, component TEXT, repository TEXT, number INTEGER, version TEXT,
  path TEXT, object_uuid TEXT, sha256 TEXT, report TEXT REFERENCES reports(fingerprint),
  PRIMARY KEY(revision,path,report));
CREATE TABLE IF NOT EXISTS reviews (
  target TEXT, base TEXT, scope TEXT, profile TEXT, summary TEXT NOT NULL,
  PRIMARY KEY(target,base,scope,profile));
CREATE TABLE IF NOT EXISTS events (
  target TEXT, base TEXT, scope TEXT, profile TEXT, signature TEXT, status TEXT, detail TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history ON events(profile,status,signature);
CREATE INDEX IF NOT EXISTS by_review ON events(target,base,scope,profile);
CREATE TABLE IF NOT EXISTS cursor (profile TEXT PRIMARY KEY, tip TEXT);
""" + catalog.SCHEMA


def database(config):
    root = Path(config['config_path']).resolve().parent
    name = analysis.identity(config['environment'])[:24]
    path = root / '.crs-diagnostics' / (name + '.sqlite3')
    if path.resolve() != path or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError('Unsafe diagnostics database')
    path.parent.mkdir(exist_ok=True)
    return path


def _token(profile, settings, links, selection):
    # Keep the original cursor and review keys when the effective mapping is unchanged.
    key = [profile, settings.get('bslls'), settings.get('v8std'), links]
    if selection.enabled:
        key.append('exclude_vendor_locked')
    return analysis.identity(key)


def _metadata(git, commit, rows):
    message = git.execute('show','-s','--format=%B',commit).stdout.decode()
    comment, marker, trailer = message.rpartition('\n\nCRS-Revision: ')
    if not marker:
        return {}
    meta = json.loads(trailer)
    if any(rows[meta['path']][k] != meta[k] for k in ('number','repository_id','repository_version','profile')):
        raise ValueError('Unbound revision metadata')
    tasks = sorted(set(re.findall(r'\b[A-Z][A-Z0-9_]+-[0-9]+\b', comment)))
    return {meta['path']: dict(author=meta['author'], user_id=meta['user_id'], date=meta['date'], tasks=tasks)}


def _version(row):
    return {k: row[k] for k in ('profile','number','repository_id','repository_version')}


def _batch(db, settings, profile, entries, files, deadline, stats):
    # A batch is an isolated source context. Do not mix results when neighbours,
    # rule settings, paths, or the analyzer binary change.
    fingerprint = analysis.identity([profile, entries])
    cached = db.execute('SELECT results FROM reports WHERE fingerprint=?', (fingerprint,)).fetchone()
    if cached:
        stats['reused'] += len(files)
        return json.loads(cached[0]), fingerprint
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ValueError('Analysis time limit')
    results = analysis.analyze(settings, files, remaining)
    _store(db, fingerprint, profile, results)
    stats['analyzed'] += len(files)
    return results, fingerprint


def _store(db, fingerprint, profile, results):
    db.execute('INSERT INTO reports VALUES (?,?,?)',
               (fingerprint,json.dumps(profile),json.dumps(results,ensure_ascii=False)))
    catalog.index_report(db, fingerprint, profile, results)


def _bind(db, commit, component, row, report, modules):
    db.executemany('INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?,?,?)',
                   ((commit,component,row['repository_id'],row['number'],row['repository_version'],
                     path,owner,digest,report) for path,owner,digest in modules))


def _side(db, git, commit, component, paths, row, settings, profile, deadline, stats, selection):
    if not row:
        return []
    declarations = {p:support.declaration(p, component) for p in paths}
    names = paths | {xml for xml, _, _ in declarations.values()}
    entries = git.entries(commit, names)
    data = git.blobs(list(entries.items()))
    modules = {p:data[p] for p in sorted(paths) if p in data}
    if not modules:
        return []
    inputs, owners = {}, {}
    recovered = selection.recover(row, modules, entries, contents=modules)
    for path in modules:
        xml, slot, command = declarations[path]
        owner = recovered.get(path)
        if xml in data and '/Ext/' in path:
            owner = support.resolve(data[xml], {path:command}).get(path)
        if not owner and path not in stats['unresolved']:
            stats['unresolved'].append(path)
        owners[path] = owner, slot
        inputs[path] = [analysis.digest(data[path]), owner, entries.get(xml,b'').decode()]
    results, report = _batch(db, settings, profile, inputs, modules, deadline, stats)
    _bind(db, commit, component, row, report, ((p,owners[p][0],inputs[p][0]) for p in modules))
    found = []
    for path, module in results.items():
        owner, slot = owners[path]
        for finding in module:
            key = [row['repository_id'], owner or path, slot, finding['method'].casefold(),
                   finding['rule'], finding['anchor']]
            found.append(dict(finding, path=path, object_uuid=owner, signature=analysis.identity(key)))
    return found


def _group(items):
    groups = defaultdict(list)
    for item in items:
        groups[item['signature']].append(item)
    return groups


def _score(item):
    return analysis.LEVELS[item['severity']], item['metric'] or 0


def _compare(before, after, seen):
    left, right = _group(before), _group(after)
    for key in sorted(left.keys() | right.keys()):
        old, new = left[key], right[key]
        # Match equal observations first, including repeated identical lines.
        matched = Counter(map(_score,old)) & Counter(map(_score,new))
        def rest(items):
            counts = matched.copy()
            for item in sorted(items,key=_score):
                if counts[_score(item)]:
                    counts[_score(item)] -= 1
                else:
                    yield item
        for a,b in zip_longest(rest(old),rest(new)):
            if not a:
                status = 'returned' if seen(key) else 'new'
            elif not b:
                status = 'fixed'
            else:
                status = 'worsened' if _score(b) > _score(a) else 'improved'
            yield dict(status=status, before=a, after=b, signature=key)


def _paths(git, base, target, scope):
    if not base:
        return set()
    raw = git.execute('diff','--no-renames','--no-ext-diff','--name-only','-z',base,target,'--',scope or 'src').stdout
    return {snapshot.checked_path(p) for p in raw.decode().split('\0') if p.lower().endswith('.bsl')}


def _history(git):
    head = git.head()
    if not head:
        raise ValueError('No published environment')
    return git.execute('rev-list','--first-parent',head).stdout.decode().splitlines()


def _pair(db, git, config, profile, history, target, base, scope, deadline, token, links, selection):
    settings = config['diagnostics']
    env = config['environment']
    args = (target,base,scope,token)
    existing = db.execute('SELECT summary FROM reviews WHERE target=? AND base=? AND scope=? AND profile=?',
                          args).fetchone()
    selection.recovered.clear()
    if existing:
        saved = json.loads(existing[0])
        # A retained generation may have appeared or been cleaned up since the
        # last review. Rebuild only derived events, inside the caller's transaction.
        if not (saved.get('sqlite_owners') or saved.get('unresolved') or
                saved.get('vendor_filter',{}).get('states',{}).get('unknown_owner')):
            return dict(saved,cached=True),args
        db.execute('DELETE FROM events WHERE target=? AND base=? AND scope=? AND profile=?', args)
        db.execute('DELETE FROM reviews WHERE target=? AND base=? AND scope=? AND profile=?', args)
    prior = snapshot.read_snapshot(git,base,env)
    current = snapshot.read_snapshot(git,target,env)
    meta = _metadata(git,target,current)
    paths = _paths(git,base,target,scope)
    stats = dict(analyzed=0,reused=0,unresolved=[])
    changes, components, gaps = [], [], []
    decisions = {}
    ancestors = set(history[history.index(base):]) if base else set()
    def seen(key):
        return any(r[0] in ancestors for r in db.execute(
            "SELECT target FROM events WHERE profile=? AND status='fixed' AND signature=?", (token,key)))
    if prior.keys() - current.keys():
        gaps.append('removed_component')
    for component,row in current.items():
        if scope and scope != component:
            continue
        if config['components'].get(component) != row['profile']:
            raise ValueError('Component outside the selected environment')
        prev = prior.get(component)
        if prev and prev['repository_id'] != row['repository_id']:
            raise ValueError('Repository binding changed')
        if prev and prev['number'] == row['number']:
            if prev != row:
                raise ValueError('Snapshot changed within one version')
            continue
        who = meta.get(component,{}) if history[history.index(target)+1:][:1] == [base] else {}
        revision = dict(component=component, source=_version(prev) if prev else None, target=_version(row),
                        author=who.get('author'), tasks=who.get('tasks',[]), user_id=who.get('user_id'),
                        date=who.get('date'))
        components.append(revision)
        if not prev:
            gaps.append('initial_snapshot')
            continue
        if not who:
            gaps.append('unattributed_range')
        elif not who.get('tasks'):
            gaps.append('task_not_identified')
        selected = {p for p in paths if p.startswith(component+'/')}
        if selected and selection.enabled:
            found = selection.changes(target, row, base, prev, selected)
            decisions.update(found)
            selected = {p for p in selected if found[p][1] != 'locked'}
        if not selected:
            continue
        def side(commit, record):
            return _side(db,git,commit,component,selected,record,settings,profile,deadline,stats,selection)
        before, after = side(base,prev), side(target,row)
        for delta in _compare(before,after,seen):
            finding = delta['after'] or delta['before']
            if settings.get('bslls'):
                changes.append(dict(delta,**revision,kind='diagnostic'))
            standards = links.get(finding['rule'])
            if settings.get('v8std') and standards:
                changes.append(dict(delta,**revision,kind='recommendation',standards=standards))
    if stats['analyzed'] and analysis.profile(settings) != profile:
        raise ValueError('Analyzer changed while indexing')
    if stats['unresolved']:
        gaps.append('unknown_object')
    summary = dict(environment=env, commit=target, from_commit=base or None, components=components,
                   coverage='changed_modules_only', complete=False, limitations=sorted(set(gaps+['isolated_bsl_context'])),
                   analyzer=profile, crs_version='0.1.0', modules=len(paths), total=len(changes),
                   diagnostics=dict(Counter(e['status'] for e in changes if e['kind']=='diagnostic')),
                   recommendations=dict(Counter(e['status'] for e in changes if e['kind']=='recommendation')),
                   status='partial', **stats)
    if selection.recovered:
        summary['sqlite_owners'] = len(selection.recovered)
    if selection.enabled:
        summary['vendor_filter'] = selection.summarize(decisions)
    db.execute('INSERT INTO reviews VALUES(?,?,?,?,?)', (*args,json.dumps(summary,ensure_ascii=False)))
    db.executemany('INSERT INTO events VALUES(?,?,?,?,?,?,?)',
                   ((*args,e['signature'],e['status'],json.dumps(e,ensure_ascii=False)) for e in changes))
    return summary,args


def _select(git, config, history, params):
    scope = params.get('component','')
    if scope and scope not in config['components']:
        raise ValueError('Unknown component')
    if 'to_version' in params:
        want = {params['to_version'],params['from_version']}
        found = {}
        # The newest commit with a given component number may include later
        # revisions of another repository. Only compare the selected component.
        for commit in history:
            row = snapshot.read_snapshot(git,commit,config['environment']).get(scope)
            if row and row['number'] in want:
                found.setdefault(row['number'],commit)
            if found.keys()==want:
                return found[params['to_version']],found[params['from_version']],scope
        raise ValueError('Version is not in this environment history')
    target = params.get('commit',history[0])
    if target not in history:
        raise ValueError('Commit outside this environment')
    parents = history[history.index(target)+1:]
    base = params.get('from_commit',parents[0] if parents else '')
    if base and base not in parents:
        raise ValueError('Invalid comparison base')
    return target,base,scope


def import_report(config, document):
    """Attach an operator-provided report to verified Git blobs, outside the analysis cache."""
    commit, component = document['commit'], document['component']
    git = Git(config['git_directory'], 'storage/' + config['environment'])
    if document['environment'] != config['environment'] or commit not in _history(git):
        raise ValueError('Report outside this environment')
    row = groups.component_row(git, config, commit, component)
    profile = dict(analyzer=document['analyzer'], version=document['version'], source='import')
    if not isinstance(profile['version'], str) or not profile['version'].strip():
        raise ValueError('Missing analyzer version')
    files = document['files']
    if not isinstance(files, dict) or not files:
        raise ValueError('Missing report files')
    for path, file in files.items():
        if not (snapshot.checked_path(path).startswith(component + '/') and path.lower().endswith('.bsl')
                and isinstance(file['findings'], list)):
            raise ValueError('Invalid diagnostic module')
        for finding in file['findings']:
            groups.position(finding)
            if not (catalog.RULE_ID.fullmatch(profile['analyzer'] + ':' + finding['rule']) and
                    all(isinstance(finding[k], str) for k in ('severity', 'message'))):
                raise ValueError('Invalid finding')
    if not catalog.RULE_ID.fullmatch(profile['analyzer'] + ':rule'):
        raise ValueError('Invalid analyzer')
    declarations = defaultdict(dict)
    for path in files:
        xml, _, command = support.declaration(path, component)
        declarations[xml][path] = command
    entries = git.entries(commit, set(files) | declarations.keys())
    owners = {}

    def check(path, stream, size):
        raw = stream.read(size)
        if len(raw) != size:
            raise ValueError('Incomplete Git blob')
        if path in files:
            if analysis.digest(raw) != files[path]['sha256']:
                raise ValueError('Report does not match Git')
        else:
            owners.update(support.resolve(raw, declarations[path]))

    if not files.keys() <= entries.keys():
        raise ValueError('Missing report source')
    git.read_blobs(list(entries.items()), check)
    owners.update(support.Selection(git, False, config).recover(row, files, entries))
    key = analysis.identity(['import', profile, commit, component, files])
    results = {path:file['findings'] for path,file in files.items()}
    with closing(sqlite3.connect(database(config),timeout=15)) as db:
        _open(db)
        catalog.initialize(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM reports WHERE fingerprint=?', (key,)).fetchone():
                _store(db, key, profile, results)
                _bind(db, commit, component, row, key,
                      ((path,owners.get(path),file['sha256']) for path,file in files.items()))
    return key


def _open(db):
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript(SCHEMA)


def _run(config, params, sync):
    settings = config.get('diagnostics') or {}
    saved = not sync and params.get('view') in ('reports', 'groups', 'scope')
    if not settings and not saved:
        return dict(status='disabled',complete=False)
    if not saved:
        deadline = monotonic()+settings['timeout_seconds']
    git = Git(config['git_directory'],'storage/'+config['environment'])
    history = _history(git)
    default = settings.get('exclude_vendor_locked', config.get('exclude_vendor_locked', False))
    selection = support.Selection(git, params.get('exclude_vendor_locked', default), config)
    if saved and params['view'] == 'scope':
        target,_,component = _select(git, config, history, params)
        row = groups.component_row(git, config, target, component)
        return dict(selection.preview(target, row, params), environment=config['environment'])
    if sync and history[0] != sync['commit']:
        raise ValueError('Snapshot advanced')
    with closing(sqlite3.connect(database(config),timeout=15)) as db:
        _open(db)
        if saved:
            target,_,_ = _select(git,config,history,params)
            catalog.initialize(db)
            with db:
                db.execute('BEGIN')
                return groups.review(db, git, config, target, params, selection)
        if sync:
            # Persist the start before loading the analyzer. A missing JAR must
            # not lose a multi-commit range on the next no-op synchronization.
            previous = sync.get('previous_commit')
            if previous == history[0]:
                previous = history[1] if len(history)>1 else None
            with db:
                db.execute("INSERT OR IGNORE INTO cursor VALUES('pending',?)",(previous or '',))
        profile = analysis.profile(settings)
        analyzer = profile.get('analyzer', 'bslls')
        links = catalog.initialize(db, analyzer)
        key = _token(profile, settings, links, selection)
        if sync:
            row = db.execute('SELECT tip FROM cursor WHERE profile=?',(key,)).fetchone()
            last = row[0] if row else db.execute("SELECT tip FROM cursor WHERE profile='pending'").fetchone()[0]
            if last and last not in history:
                raise ValueError('Diagnostics history diverged')
            pending = history[:history.index(last)] if last else history[:1]
            if not row:
                with db:
                    db.execute('INSERT OR IGNORE INTO cursor VALUES(?,?)',(key,last or ''))
            summaries = []
            for target in reversed(pending):
                base = history[history.index(target)+1:][:1]
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    review,_ = _pair(db,git,config,profile,history,target,base[0] if base else '','',deadline,key,links,selection)
                    if db.execute('UPDATE cursor SET tip=? WHERE profile=? AND tip=?',
                                  (target,key,last or '')).rowcount != 1:
                        raise ValueError('Concurrent diagnostics update')
                last = target
                fields = ('commit','modules','diagnostics','recommendations','limitations','vendor_filter')
                summaries.append({k:review[k] for k in fields if k in review})
            with db:
                db.execute("DELETE FROM cursor WHERE profile='pending'")
            return dict(status='partial' if pending else 'reuse', complete=False, coverage='changed_modules_only',
                        commit=history[0],commits=summaries)
        target,base,scope = _select(git,config,history,params)
        with db:
            db.execute('BEGIN IMMEDIATE')
            review,args = _pair(db,git,config,profile,history,target,base,scope,deadline,key,links,selection)
            offset,limit = params.get('offset',0),params.get('limit',100)
            items = db.execute('SELECT detail FROM events WHERE target=? AND base=? AND scope=? AND profile=? '
                               'ORDER BY rowid LIMIT ? OFFSET ?',(*args,limit,offset))
            # Also qualify events saved by older versions without rewriting history.
            page = [json.loads(r[0]) for r in items]
            for item in page:
                item['rule_id'] = analyzer + ':' + (item['after'] or item['before'])['rule']
            return dict(review,offset=offset,items=page)


def run(config, params, *, sync=None):
    """Diagnostics failures must neither erase old findings nor advance the cursor."""
    try:
        return _run(config,params,sync)
    except ERRORS as error:
        return dict(status='incomplete',complete=False,environment=config['environment'],
                    error=type(error).__name__,reason='diagnostics_unavailable',items=[])
