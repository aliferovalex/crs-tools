"""Read-only, stable RLM sources built from verified CRS snapshots."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time
import uuid
from crs_tools.workspace import rlm_delta, rlm_recovery
from crs_tools.workspace.timing import stage as timed

from crs_tools.storage.frozen_inputs import frozen_file, is_link, relative, require_link
from crs_tools.workspace import git_baseline
from crs_tools.runtime import resource_limits
from crs_tools.runtime import tool_version


MINIMUM_VERSION = (1, 53, 0)


def _save(path, value):
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex)
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not is_link(info)


def _initial(source, target, files, branches):
    """Walk physical directories once, refusing unrecorded reparse points."""
    if isinstance(source, git_baseline.Tree):
        if source.inventory(target) != {k:dict(bytes=v['bytes'], sha256=v['sha256']) for k,v in files.items()}:
            raise ValueError('Git sources differ from the frozen inventory')
        return
    def visit(job):
        directory, dest, prefix = job
        if prefix:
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
                    path = require_link(source, name, branches[name])
                elif is_link(info):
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
        from crs_tools.exports import partial_baseline
        data = partial_baseline.verify(folder, manifest)
        return data['files'], data.get('shared_directories', {})
    from crs_tools.workspace import repository_baseline
    return repository_baseline.complete_inventory(folder, manifest), {}


def _metadata(manifest, files):
    return dict(schema=1, repository_id=manifest['repository_id'], root_id=manifest['root_id'],
                baseline_id=manifest['baseline_id'], repository_version=manifest['repository_version'],
                coverage_sha256=manifest.get('coverage_sha256'),
                configuration_sha256=files['Configuration.xml']['sha256'])


def verify_projection(root, files):
    """Verify actual files on recovery, including additions outside the journal."""
    seen = set()
    def visit(folder, prefix):
        with os.scandir(folder) as entries:
            for entry in entries:
                name = prefix + entry.name
                info = entry.stat(follow_symlinks=False)
                if is_link(info):
                    raise ValueError('Unsafe link in managed sources')
                if stat.S_ISDIR(info.st_mode):
                    visit(entry.path, name + '/')
                elif not _regular(info) or name not in files or resource_limits.file_digest(Path(entry.path)) != files[name]:
                    raise ValueError('Unmanaged or edited RLM file: ' + name)
                else:
                    seen.add(name)
    visit(root, '')
    if seen != files.keys():
        raise ValueError('Missing files in managed sources')


def resume_stage(root, old, tree):
    if not old or root.exists() or not old.get('stage') or old.get('tree') != tree:
        return
    name, device, inode = old['stage']
    if (len(name) != 2 or any(c not in '0123456789abcdef' for c in name)
            or old['status'] != 'pending' or not inode):
        raise ValueError('Invalid projection journal')
    stage = root.with_name(name)
    info = stage.lstat()
    if is_link(info) or (info.st_dev, info.st_ino) != (device, inode):
        raise ValueError('Projection stage changed')
    verify_projection(stage, old['files'])
    stage.rename(root)


def _first(source, root, files, branches, state_file, state):
    if root.exists() or root.is_symlink():
        raise ValueError('RLM directory must be new or managed by CRS')
    # Keep the stage no longer than "cf". Plain mkdir inherits the parent's
    # ACL, unlike a private temporary directory on recent Windows Python.
    for _ in range(64):
        stage = root.with_name(uuid.uuid4().hex[:2])
        if stage == root:
            continue
        try:
            stage.mkdir()
        except FileExistsError:
            continue
        break
    else:
        raise FileExistsError('No free RLM staging directory')
    identity = stage.lstat()
    pending = False
    try:
        _initial(source, stage, files, branches)
        journal = dict(state, status='pending')
        if isinstance(source, git_baseline.Tree):
            journal['stage'] = [stage.name, identity.st_dev, identity.st_ino]
        _save(state_file, journal)
        pending = True
        if not os.path.samestat(identity, stage.lstat()) or root.exists() or root.is_symlink():
            raise ValueError('RLM publication directory changed')
        stage.rename(root)
    except BaseException:
        if stage.exists() and os.path.samestat(identity, stage.lstat()):
            import shutil
            shutil.rmtree(stage)
        if pending and not root.exists():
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


def project(source, root, files, branches, state_file, state, old, *, verified=None):
    if isinstance(source, git_baseline.Tree):
        state['tree'] = source.tree
    if old is None:
        _first(source, root, files, branches, state_file, state)
        return len(files), True, dict(added=len(files), modified=0, removed=0)
    paths = path_changes(old['files'], state['files'])
    if isinstance(source, git_baseline.Source) and old.get('tree') and old['status'] == 'ready':
        changed_paths = source.changed(old['tree'])
        if changed_paths != set().union(*paths.values()):
            raise ValueError('Git changes differ from the projected XML inventory')
        if verified is not None:
            verified.update(changed_paths)
    changed, rebuild = _apply(source, root, files, state_file, state, old, paths)
    return changed, rebuild, {kind: len(names) for kind, names in paths.items()}


def _apply(source, root, files, state_file, state, old, paths):
    """Journal permitted replacements before the first change. Never write through a link."""
    previous = old['files']
    pending = old.get('replacing', {})
    current = state['files']
    names = set(pending).union(*paths.values())
    replacements = {}
    selected = {}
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
        if name not in current:
            replacements[name] = None
        else:
            if isinstance(source, git_baseline.Tree):
                selected[name] = files[name]
                size, modified = files[name]['bytes'], time.time()
            else:
                src = frozen_file(source, name, files[name])
                replacements[name] = src
                stamp = src.stat()
                size, modified = stamp.st_size, stamp.st_mtime
            if (info and name.lower().endswith('.bsl') and info.st_size == size
                    and abs(info.st_mtime - modified) <= 1):
                rebuild = True
    if selected:
        source.read_files(selected, replacements.__setitem__)
        if not selected.keys() <= replacements.keys():
            raise ValueError('Incomplete Git selection for analysis')
    if replacements:
        # Preserve the actual pre-change identities even when retrying a failed delta.
        before = previous.copy()
        for name in pending:
            if _existing(root, name):
                before[name] = resource_limits.file_digest(root/name)
            else:
                before.pop(name, None)
        _save(state_file, dict(old, status='pending', source_status='pending', files=before,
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


def _component(git, commit):
    oid = git_baseline._oid(commit)
    return git.execute('rev-parse', '--verify', oid + ':src/cf').stdout.decode().strip()


def _cf_listing(files):
    """Mirror RLM's shallow listing using only the verified component inventory."""
    if 'Configuration.xml' not in files:
        return None
    directories = set()
    modules = 0
    for path in files:
        parts = path.split('/', 4)
        directories.update(parts[:-1][:3])
        if len(parts) <= 4 and path.endswith('.bsl'):
            modules += 1
    if 'Ext' in directories:
        return dict(directories=sorted(directories), modules=modules)


def _delta_plan(source, old, state, db, root, names):
    """Prove what RLM indexed even if the checkout advanced after indexing."""
    if not isinstance(source, git_baseline.Tree) or not old.get('tree'):
        return None
    if not names and (old['tree'] != source.tree or old['files'] != state['files']):
        return None
    if not old.get('commit') or not state.get('commit') or root.parts[-2:] != ('src', 'cf'):
        return None
    try:
        if _check(db, old['files'], root) != old.get('counts'):
            return None
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
            meta = dict(conn.execute('SELECT key,value FROM index_meta'))
        head, dirty = meta['git_head_commit'], meta['git_dirty_paths']
        if (_component(source.git, old['commit']) != old['tree']
                or _component(source.git, state['commit']) != source.tree):
            return None
        before = old['tree'] if head == old['commit'] else _component(source.git, head)
        expected = set() if before == old['tree'] else git_baseline.Tree(source.git, old['tree']).changed(before)
        dirty_paths = json.loads(dirty)
        if not isinstance(dirty_paths, list) or sorted(expected) != sorted(dirty_paths):
            return None
    except (ValueError, KeyError, TypeError, sqlite3.Error):
        return None
    modules = {name for name in names if name.lower().endswith('.bsl')}
    added = sum(path not in old['files'] for path in modules)
    removed = sum(path not in state['files'] for path in modules)
    return dict(root=str(root), database=str(db), compact=old['profile']['compact'],
                head=head, dirty=dirty, commit=state['commit'], paths=sorted(names),
                counts=dict(added=added, changed=len(modules)-added-removed, removed=removed))


def _verified_selectors(projections, names, previous, current):
    return {path: selectors for path, (before, after, selectors) in projections.items()
            if path in names and previous.get(path) == before and current.get(path) == after}


def _listing_plan(plan, files, previous, names):
    # The root XML itself is parsed afresh by RLM. Format and navigation
    # depend only on the current verified inventory, even on a root change.
    if names:
        listing = _cf_listing(files)
        if listing:
            # Paths were checked against both inventories and the immutable Git trees.
            def shallow(path):
                return path.endswith('.bsl') and path.count('/') <= 3
            growth = sum((path in files) - (path in previous) for path in names if shallow(path))
            plan.update(listing=listing, previous_modules=listing['modules'] - growth)
            # The root inventory is a navigation file, not a metadata descriptor.
            if (plan.get('release') == '1.53.0'
                    and all(path in previous and path in files and
                            (path.endswith('.bsl') or path == 'ConfigDumpInfo.xml') for path in names)
                    and any(path.endswith('.bsl') for path in names)):
                plan['module_delta'] = True
            if any(not path.lower().endswith('.bsl') for path in names):
                plan['navigation'] = rlm_delta.navigation_digest(files)


def _update_delta(settings, source, old, state, names, extensions=None, *, extensions_changed=False):
    exe = Path(settings['executable'])
    python = exe.with_name('python.exe' if os.name == 'nt' else 'python')
    if (not exe.is_absolute() or exe.name not in ('rlm-bsl-index', 'rlm-bsl-index.exe')
            or not (exe.parent.parent/'pyvenv.cfg').is_file() or not python.is_file()):
        return False
    db = _index_path(old['profile'], old['index_file'])
    plan = _delta_plan(source, old, state, db, Path(settings['directory']), names)
    if plan is None:
        return False
    plan['release'] = settings['release']
    if state.get('attempt'):
        plan['receipt'] = rlm_recovery.token(state)
    _listing_plan(plan, state['files'], old['files'], names)
    plan['role_selectors'] = _verified_selectors(settings.get('role_projections', {}), names,
                                                 old['files'], state['files'])
    if extensions or extensions_changed:
        plan['extensions_changed'] = extensions_changed
        plan['extensions'] = extensions
        plan['previous_tree'] = old['tree']
        plan['tree'] = state['tree']
        if plan.get('module_delta') or all(path.lower().endswith('.bsl') for path in names):
            plan['previous_scans'] = old.get('override_scans', {})
    done = subprocess.run([str(python), '-I', '-B', rlm_delta.__file__],
                          input=json.dumps(plan, ensure_ascii=False).encode(), capture_output=True,
                          timeout=settings['timeout_seconds'], env=_environment(settings))
    if done.returncode == 78:  # Declined before writing.
        return False
    if done.returncode:
        raise ValueError('RLM index delta failed')
    result = json.loads(done.stdout)
    if result.get('confirmed') and 'receipt' in plan:
        state['managed'] = True
    state['delta_stats'] = result['delta']
    if 'extensions' in plan:
        state['override_scans'] = result['scans']
        state['override_stats'] = result['stats']
    return True


def _environment(settings):
    env = dict(os.environ, RLM_INDEX_DIR=settings['index_directory'], PYTHONUTF8='1')
    env.setdefault('RLM_INDEX_WORKERS', '3')
    return env


def _run(settings, operation):
    args = [settings['executable'], 'index', operation, settings['directory']]
    if operation == 'build' and settings['compact']:
        args.extend(['--no-calls', '--no-metadata'])
    done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, env=_environment(settings),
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
    from crs_tools.workspace import repository_baseline
    index_file = _index_path(state['profile'], index_file)
    if not index_file.is_file():
        raise ValueError('RLM index is missing')
    counts = _check(index_file, state['files'], root)
    if state.get('managed') and not rlm_recovery.confirmed(index_file, root, state):
        raise ValueError('RLM transaction does not match the selected trees')
    if repository_baseline.header(cache)['baseline_id'] != state['baseline_id']:
        raise ValueError('XML snapshot changed during indexing')
    state.pop('previous_index', None)
    _save(side, dict(state, status='ready', counts=counts, index_file=str(index_file)))
    return counts


def _synchronize(config, result, root, settings):
    from crs_tools.workspace import repository_baseline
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
                or old['root_id'] != manifest['root_id']):
            raise ValueError('RLM directory belongs to another workspace or is missing')
        if isinstance(source, git_baseline.Tree):
            resume_stage(root, old, source.tree)
        if not root.is_dir():
            raise ValueError('RLM directory is missing')
        if result.get('verify_sources') and settings and old.get('release') != settings.get('release'):
            old = dict(old, status='pending')
    profile = {k: settings[k] for k in ('index_directory', 'executable', 'compact')} if settings else None
    binding = result.get('analysis_binding', {})
    extensions = result.get('analysis_extensions')
    if extensions is not None:
        binding = dict(binding, extension_trees=extensions)
    extensions_changed = (extensions is not None and old is not None
                          and old.get('extension_trees', {}) != extensions)
    if binding and isinstance(source, git_baseline.Tree) and source.tree != binding['tree']:
        raise ValueError('RLM source differs from the published Git tree')
    inventory = result.get('analysis_inventory')
    if result.get('verify_sources') and old and not old.get('replacing'):
        verify_projection(root, old['files'])
        if binding and old.get('tree') == binding['tree']:
            inventory = inventory or _inventory(folder, manifest)
            if old['files'] != {k:v['sha256'] for k,v in inventory[0].items()}:
                raise ValueError('Recovered projection differs from Git')
    if old and old['status'] == 'ready' and settings and old.get('profile') == profile:
        db = _index_path(profile, old['index_file'])
        if old.get('managed') and not rlm_recovery.confirmed(db, root, old):
            old = dict(old, status='pending')
        elif (result.get('verify_sources') and not old.get('managed') and isinstance(source, git_baseline.Source)
              and old.get('tree') == source.tree and not _delta_plan(source, old, old, db, root, set())):
            old = dict(old, status='pending')
    if old and old['status'] == 'ready' and old.get('profile') == profile:
        if not _existing(root, 'Configuration.xml'):
            raise ValueError('RLM configuration file is missing')
        if not settings and old['baseline_id'] == manifest['baseline_id'] and all(
                old.get(k) == v for k, v in binding.items()):
            return dict(status='ready', operation='reuse', changed_files=0,
                        path_counts=dict(added=0, modified=0, removed=0))
        db = _index_path(profile, old['index_file']) if settings else None
        if db and db.is_file() and old['baseline_id'] == manifest['baseline_id'] and not extensions_changed:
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
                    updated = dict(old, counts=counts, **binding)
                    if updated.get('commit') != old.get('commit'):
                        updated.pop('managed', None)
                    _save(side, updated)
                return dict(status='ready', operation='reuse', changed_files=0,
                            path_counts=dict(added=0, modified=0, removed=0), **counts)
    files, branches = inventory or _inventory(folder, manifest)
    state = dict(_metadata(manifest, files), profile=profile, status='pending',
                 files={k: row['sha256'] for k, row in files.items()}, **binding)
    previous = rlm_recovery.remember(old) if settings else None
    if previous:
        old = dict(old, previous_index=previous)
    verified = set()
    retry = old and old['status'] == 'pending'
    projected = (retry and old.get('source_status') == 'ready' and not old.get('replacing')
                 and all(old.get(k) == v for k,v in state.items() if k != 'status'))
    with timed('sources.cf'):
        if projected:
            if not result.get('verify_sources'):
                verify_projection(root, state['files'])
            changed, rebuild, paths = 0, True, dict(added=0, modified=0, removed=0)
        else:
            changed, rebuild, paths = project(source, root, files, branches, side, state, old, verified=verified)
            if retry and result.get('verify_sources'):
                verify_projection(root, state['files'])
    state['source_status'] = 'ready'
    if not settings:
        _save(side, dict(state, status='ready'))
        return dict(status='ready', operation='project', changed_files=changed, path_counts=paths)
    state['release'] = settings.get('release')
    if projected and old.get('index_file') and old.get('release') == settings.get('release'):
        db = _index_path(profile, old['index_file'])
        if rlm_recovery.confirmed(db, root, old):
            state.update(managed=True, attempt=old['attempt'])
            counts = _finish(cache, root, side, state, db)
            return dict(status='ready', operation='reuse', mode='recovered', changed_files=0,
                        path_counts=paths, **counts)
    if retry and previous:
        restored = rlm_recovery.previous(previous, source, state, files, root, _delta_plan)
        if restored:
            old, verified = restored
            extensions_changed = bool(old.get('rescan') or old.get('extension_trees', {}) != (extensions or {}))
            rebuild = not (verified or extensions_changed)
    rebuild = rebuild or old.get('profile') != profile or not Path(old['index_file']).is_file()
    if not rebuild:
        state.update(attempt=uuid.uuid4().hex, index_file=old['index_file'], previous_index=previous)
    _save(side, state)
    started = time.monotonic()
    with timed('rlm.delta'):
        delta = not rebuild and (bool(verified) or extensions_changed) and _update_delta(
            settings, source, old, state, verified, extensions, extensions_changed=extensions_changed)
    # RLM may ignore the entire CF delta, e.g. a picture changed alongside an extension.
    if not delta and (extensions_changed or retry):
        rebuild = True
    operation = 'build' if rebuild else 'update'
    if not delta:
        with timed('rlm.cli'):
            output = _run(settings, operation)
    if rebuild:
        index_file = next((s.partition(':')[2].strip() for s in output.splitlines()
                           if s.strip().startswith('DB path:')), None)
        if not index_file:
            raise ValueError('RLM did not report the index path')
    else:
        index_file = old['index_file']
    stats = state.pop('override_stats', None)
    details = state.pop('delta_stats', None)
    with timed('rlm.verify'):
        counts = _finish(cache, root, side, state, index_file)
    if details is not None:
        counts['delta'] = details
    if stats is not None:
        counts['overrides'] = stats
    return dict(status='ready', operation=operation, changed_files=changed, path_counts=paths,
                mode='git_delta' if delta else 'cli', index_seconds=round(time.monotonic()-started, 3), **counts)


def refresh(config, result):
    """Index only a published snapshot. A failed side effect must not roll it back."""
    from crs_tools.cache import repository_cache
    settings = config.get('rlm')
    root = Path(settings['directory']) if settings else result['source_directory'] / 'cf'
    report = dict(directory=str(root), baseline_id=result['baseline_id'], **result.get('analysis_binding', {}))
    try:
        if settings:
            # A venv can upgrade the package without replacing its CLI launcher.
            version = tool_version.require(settings['executable'], 'rlm-bsl-index', MINIMUM_VERSION,
                                           timeout=min(settings['timeout_seconds'], 15))
            report['version'] = '.'.join(map(str, version))
            settings = dict(settings, release=report['version'], role_projections=config.get('role_projections', {}))
        if not root.name or not root.is_absolute() or root.resolve() != root:
            raise ValueError('RLM requires a physical directory')
        for other in (config['cache_directory'], result.get('working_directory'), settings and settings['index_directory']):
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
