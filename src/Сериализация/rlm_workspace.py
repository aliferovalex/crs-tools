"""Read-only, stable RLM sources built from verified CRS snapshots."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time
import uuid

from frozen_inputs import frozen_bytes, frozen_file, relative
import git_baseline
import partial_snapshot
import resource_limits


def _save(path, value):
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex)
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not partial_snapshot._is_link(info)


def _initial(source, target, files, branches):
    """Walk physical directories once, refusing unrecorded reparse points."""
    if isinstance(source, git_baseline.Tree):
        target.mkdir()
        if source.inventory(target) != {k:dict(bytes=v['bytes'], sha256=v['sha256']) for k,v in files.items()}:
            raise ValueError('Git sources differ from the frozen inventory')
        return
    def visit(job):
        directory, dest, prefix = job
        dest.mkdir()
        children = []
        linked = 0
        with os.scandir(directory) as entries:
            for entry in entries:
                name = prefix + entry.name
                path = Path(entry.path)
                out = dest / entry.name
                info = entry.stat(follow_symlinks=False)
                if name in branches:
                    path = partial_snapshot.require_link(source, name, branches[name])
                elif partial_snapshot._is_link(info):
                    raise ValueError('Unexpected link in RLM source')
                elif _regular(info):
                    if name in files:
                        if info.st_size != files[name]['bytes']:
                            raise ValueError('RLM source size changed')
                        os.link(path, out)
                        linked += 1
                    continue
                elif not stat.S_ISDIR(info.st_mode):
                    raise ValueError('Unexpected RLM source type')
                children.append((path, out, name + '/'))
        return children, linked

    count = 0
    jobs = [(source, target, '')]
    with ThreadPoolExecutor(max_workers=6) as pool:
        while jobs:
            batch, jobs = jobs, []
            for children, linked in pool.map(visit, batch):
                jobs.extend(children)
                count += linked
    if count != len(files):
        raise ValueError('Missing files in RLM source')


def _inventory(folder, manifest):
    if manifest.get('kind') == 'partial':
        import partial_baseline
        data = partial_baseline.verify(folder, manifest)
        return data['files'], data.get('shared_directories', {})
    import repository_baseline
    return repository_baseline.complete_inventory(folder, manifest), {}


def _metadata(manifest, files):
    return dict(schema=1, repository_id=manifest['repository_id'], root_id=manifest['root_id'],
                baseline_id=manifest['baseline_id'], repository_version=manifest['repository_version'],
                coverage_sha256=manifest.get('coverage_sha256'),
                configuration_sha256=files['Configuration.xml']['sha256'])


def _first(source, root, files, branches, state_file, state):
    if root.exists() or root.is_symlink():
        raise ValueError('RLM directory must be new or managed by CRS')
    stage = root.with_name('.' + root.name + '-' + uuid.uuid4().hex)
    try:
        _initial(source, stage, files, branches)
        _save(state_file, dict(state, status='pending'))
        stage.rename(root)
    except Exception:
        if stage.exists():
            import shutil
            shutil.rmtree(stage)
        if not root.exists():
            state_file.unlink(missing_ok=True)
        raise


def _existing(root, name):
    """Check all ancestors before reading or replacing a managed path."""
    path = root / relative(name)
    if path.parent.resolve() != path.parent:
        raise ValueError('Unsafe RLM parent directory')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not _regular(info):
        raise ValueError('Unexpected RLM file type')
    return info


def path_changes(before, after):
    """Compare the last projected digests, even when Git has already advanced."""
    return dict(added=after.keys() - before.keys(),
                modified={k for k in after if k in before and before[k] != after[k]},
                removed=before.keys() - after.keys())


def project(source, root, files, branches, state_file, state, old):
    if isinstance(source, git_baseline.Tree):
        state['tree'] = source.tree
    if old is None:
        _first(source, root, files, branches, state_file, state)
        return len(files), True, dict(added=len(files), modified=0, removed=0)
    paths = path_changes(old['files'], state['files'])
    if isinstance(source, git_baseline.Source) and old.get('tree') and old['status'] == 'ready':
        if source.changed(old['tree']) != set().union(*paths.values()):
            raise ValueError('Git changes differ from the projected XML inventory')
    changed, rebuild = _apply(source, root, files, state_file, state, old, paths)
    return changed, rebuild, {kind: len(names) for kind, names in paths.items()}


def _apply(source, root, files, state_file, state, old, paths):
    """Journal permitted replacements before the first change. Never write through a link."""
    previous = old['files']
    pending = old.get('replacing', {})
    current = state['files']
    names = set(pending).union(*paths.values())
    replacements = {}
    rebuild = old['status'] != 'ready'
    for name in sorted(names):
        info = _existing(root, name)
        dest = root/name
        if info:
            actual = resource_limits.file_digest(dest)
            if actual not in (previous.get(name), pending.get(name)):
                raise ValueError('Unmanaged or edited RLM file: ' + name)
            if current.get(name) == actual:
                continue
        elif name not in current:
            continue
        src = None
        if name in current:
            if isinstance(source, git_baseline.Tree):
                src = frozen_bytes(source, name, files[name])
            else:
                src = frozen_file(source, name, files[name])
            if info and name.lower().endswith('.bsl'):
                if isinstance(src, bytes):
                    size, modified = len(src), time.time()
                else:
                    stamp = src.stat()
                    size, modified = stamp.st_size, stamp.st_mtime
                if info.st_size == size and abs(info.st_mtime - modified) <= 1:
                    rebuild = True
        replacements[name] = src
    if replacements:
        # Preserve the actual pre-change identities even when retrying a failed delta.
        before = previous.copy()
        for name in pending:
            if _existing(root, name):
                before[name] = resource_limits.file_digest(root/name)
            else:
                before.pop(name, None)
        _save(state_file, dict(old, status='pending', files=before,
                               replacing={k: current.get(k) for k in replacements}))
        for name, src in replacements.items():
            dest = root/name
            if src is None:
                dest.unlink()
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name('.crs-' + uuid.uuid4().hex)
                try:
                    if isinstance(src, bytes):
                        with tmp.open('xb') as stream:
                            stream.write(src)
                    else:
                        os.link(src, tmp)
                    os.replace(tmp, dest)
                finally:
                    tmp.unlink(missing_ok=True)
    return len(replacements), rebuild


def _run(settings, operation):
    args = [settings['executable'], 'index', operation, settings['directory']]
    if operation == 'build' and settings['compact']:
        args.extend(['--no-calls', '--no-metadata'])
    env = dict(os.environ, RLM_INDEX_DIR=settings['index_directory'], PYTHONUTF8='1')
    env.setdefault('RLM_INDEX_WORKERS', '3')
    done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, env=env,
                          timeout=settings['timeout_seconds'], encoding='utf-8', errors='replace')
    if done.returncode or 'incomplete/building' in done.stdout:
        raise ValueError('RLM index ' + operation + ' failed')
    return done.stdout


def _check(index_file, files, root=None):
    """Compare the actual indexed paths without a second recursive CLI scan."""
    expected = {name for name in files if name.lower().endswith('.bsl')}
    db = sqlite3.connect(index_file.as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN')
        meta = dict(db.execute('SELECT key,value FROM index_meta'))
        if root is not None and meta.get('base_path') and Path(meta['base_path']).resolve() != root:
            raise ValueError('RLM database belongs to another source directory')
        if meta.get('build_in_progress') == '1':
            raise ValueError('RLM index is incomplete')
        actual = {row[0] for row in db.execute('SELECT rel_path FROM modules')}
        if actual != expected:
            raise ValueError('Indexed RLM modules differ from the XML snapshot')
        methods = db.execute('SELECT count(*) FROM methods').fetchone()[0]
        return dict(modules=len(actual), methods=methods)
    finally:
        db.close()


def _index_path(profile, path):
    index_file = Path(path).resolve()
    if Path(profile['index_directory']).resolve() not in index_file.parents:
        raise ValueError('RLM used a different index directory')
    return index_file


def _finish(cache, root, side, state, index_file):
    import repository_baseline
    index_file = _index_path(state['profile'], index_file)
    if not index_file.is_file():
        raise ValueError('RLM index is missing')
    counts = _check(index_file, state['files'], root)
    if repository_baseline.header(cache)['baseline_id'] != state['baseline_id']:
        raise ValueError('XML snapshot changed during indexing')
    _save(side, dict(state, status='ready', counts=counts, index_file=str(index_file)))
    return counts


def _synchronize(config, result, root, settings):
    import repository_baseline
    cache = Path(config['cache_directory']).resolve()
    manifest = repository_baseline.header(cache)
    if manifest['baseline_id'] != result['baseline_id']:
        raise ValueError('Another baseline became current')
    folder = cache/'baselines'/manifest['baseline_id']
    source = git_baseline.source(folder,manifest)
    if isinstance(source, Path) and source.resolve(strict=True) != source:
        raise ValueError('Unsafe RLM source directory')
    side = root.with_name('.' + root.name + '.crs.json')
    old = json.loads(side.read_bytes()) if side.is_file() else None
    if old is not None:
        if (old['schema'] != 1 or old['repository_id'] != manifest['repository_id']
                or old['root_id'] != manifest['root_id'] or not root.is_dir()):
            raise ValueError('RLM directory belongs to another workspace or is missing')
    profile = {k: settings[k] for k in ('index_directory', 'executable', 'compact')}
    binding = result.get('analysis_binding', {})
    if binding and isinstance(source, git_baseline.Tree) and source.tree != binding['tree']:
        raise ValueError('RLM source differs from the published Git tree')
    inventory = result.get('analysis_inventory')
    if old and old['status'] == 'ready' and old.get('profile') == profile:
        if not _existing(root, 'Configuration.xml'):
            raise ValueError('RLM configuration file is missing')
        db = _index_path(profile, old['index_file'])
        if db.is_file() and old['baseline_id'] == manifest['baseline_id']:
            if binding and (old.get('tree'), old.get('index_sha256')) != (binding['tree'], binding['index_sha256']):
                inventory = inventory or _inventory(folder, manifest)
                if old['files'] != {k: v['sha256'] for k, v in inventory[0].items()}:
                    raise ValueError('RLM projection differs from the published inventory')
            try:
                counts = _check(db, old['files'], root)
            except (sqlite3.Error, ValueError):
                old['status'] = 'pending'
            else:
                if binding and (any(old.get(k) != v for k,v in binding.items()) or old.get('counts') != counts):
                    _save(side, dict(old, counts=counts, **binding))
                return dict(status='ready', operation='reuse', changed_files=0,
                            path_counts=dict(added=0, modified=0, removed=0), **counts)
    files, branches = inventory or _inventory(folder, manifest)
    state = dict(_metadata(manifest, files), profile=profile, status='pending',
                 files={k: row['sha256'] for k, row in files.items()}, **binding)
    changed, rebuild, paths = project(source, root, files, branches, side, state, old)
    rebuild = rebuild or old.get('profile') != profile or not Path(old['index_file']).is_file()
    _save(side, state)
    operation = 'build' if rebuild else 'update'
    output = _run(settings, operation)
    if rebuild:
        index_file = next((s.partition(':')[2].strip() for s in output.splitlines()
                           if s.strip().startswith('DB path:')), None)
        if not index_file:
            raise ValueError('RLM did not report the index path')
    else:
        index_file = old['index_file']
    counts = _finish(cache, root, side, state, index_file)
    return dict(status='ready', operation=operation, changed_files=changed, path_counts=paths, **counts)


def refresh(config, result):
    """Index only a published snapshot. A failed side effect must not roll it back."""
    import repository_cache
    settings = config['rlm']
    root = Path(settings['directory'])
    report = dict(directory=str(root), baseline_id=result['baseline_id'], **result.get('analysis_binding', {}))
    try:
        if not root.name or not root.is_absolute() or root.resolve() != root:
            raise ValueError('RLM requires a physical directory')
        for other in (config['cache_directory'], result['working_directory'], settings['index_directory']):
            if other is None:
                continue
            other = Path(other).resolve()
            if root == other or root in other.parents or other in root.parents:
                raise ValueError('RLM directory must be separate from cache, working tree and index')
        lock = repository_cache.Cache(root.with_name('.' + root.name + '.sync'))
        with lock.locked():
            return dict(report, **_synchronize(config, result, root, settings))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        return dict(report, status='failed', error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
