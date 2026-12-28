"""Publish the read-only CF and CFE analysis view of one local Git snapshot."""
import json
import os
from pathlib import Path
import tempfile
from crs_tools.workspace import git_baseline
from crs_tools.workspace.timing import stage as timed

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import repository_baseline
from crs_tools.workspace import baseline_publication
from crs_tools.cache import repository_cache
from crs_tools.workspace import rlm_workspace as view


def delta_stage(old, source):
    """Reuse a Git tree only when its index matches an immutable prior generation."""
    meta, folder, files = source
    if not (old and old['coverage'] == meta['coverage'] == 'partial'
            and isinstance(folder, Path) and folder.name == 'xml'):
        return snapshot.import_tree

    def stage(git, directory, entries):
        if directory != folder:
            return snapshot.import_tree(git, directory, entries)
        from crs_tools.exports import partial_baseline
        for manifest in folder.parent.parent.glob('*/manifest.json'):
            if manifest.resolve() != manifest:
                continue
            prior = json.loads(manifest.read_bytes())
            if prior.get('kind') != 'partial' or any(prior.get(k) != old[k] for k in
                    ('repository_id', 'root_id', 'repository_version', 'platform')):
                continue
            before = partial_baseline.verify(manifest.parent, prior)['files']
            if snapshot.index_hash(before) != old['index_sha256']:
                continue
            if (before.keys() != snapshot._paths(git, old['tree']) or not before.keys() <= files.keys()
                    or len({name.casefold() for name in files}) != len(files)):
                raise ValueError('Unverified change in the main configuration file set')
            changes = {snapshot.checked_path(name): frozen_bytes(folder, name, row)
                       for name, row in files.items()
                       if name not in before or before[name]['sha256'] != row['sha256']}
            return git.tree(changes, base=old['tree']) if changes else old['tree']
        return snapshot.import_tree(git, directory, entries)
    return stage


def validate(config, main):
    root = config['source_directory']
    settings = main.get('rlm')
    if not root.name or root.resolve() != root or (settings and Path(settings['directory']) != root / 'cf'):
        raise ValueError('Expected a physical source directory and RLM at its cf child')
    for other in [config['git_directory'], main['cache_directory']] + ([settings['index_directory']] if settings else []):
        other = Path(other).resolve()
        if root == other or root in other.parents or other in root.parents:
            raise ValueError('Sources must be separate from Git, cache and index')


def _check_inventory(cache, current, cf):
    """Same repository version alone does not guarantee the same XML projection."""
    inventory, branches = view._inventory(cache / 'baselines' / current['baseline_id'], current)
    if len(inventory) != cf['files'] or snapshot.index_hash(inventory) != cf['index_sha256']:
        raise ValueError('Active XML inventory differs from the Git snapshot')
    return inventory, branches


def _extension(git, root, row, *, verify=False):
    name = snapshot.snapshot_name(row['path'].split('/')[-1])
    target = root / 'cfe' / name
    side = root / ('.cfe-' + name + '.crs.json')
    if target.resolve() != target or side.resolve() != side:
        raise ValueError('Unsafe extension source directory')
    old = json.loads(side.read_bytes()) if side.is_file() else None
    state = dict(schema=1, repository_id=row['repository_id'], root_id=row['root_id'],
                 repository_version=row['repository_version'], tree=row['tree'], status='ready')
    if old is not None:
        if any(old[k] != state[k] for k in ('schema','repository_id','root_id')):
            raise ValueError('Extension directory belongs to another source or is missing')
        view.resume_stage(target, old, row['tree'])
        if not target.is_dir():
            raise ValueError('Extension directory belongs to another source or is missing')
        if not verify and all(old.get(k) == v for k, v in state.items()) and view._existing(target, 'Configuration.xml'):
            return 0, dict(added=0, modified=0, removed=0)
    source = git_baseline.Tree(git, row['tree'])
    reuse = None
    if old and old['status'] == 'ready':
        changed = source.changed(old['tree'])
        reuse = {k:v for k,v in old['files'].items() if k not in changed}
    files = source.inventory(previous=reuse)
    if ('Configuration.xml' not in files or len(files) != row['files']
            or len({k.casefold() for k in files}) != len(files)
            or snapshot.index_hash(files) != row['index_sha256']):
        raise ValueError('Extension tree differs from the snapshot index')
    state['files'] = {k: v['sha256'] for k, v in files.items()}
    if verify and old == state:
        view.verify_projection(target, state['files'])
        return 0, dict(added=0, modified=0, removed=0)
    changed, _, paths = view.project(source, target, files, {}, side, state, old)
    if verify:
        view.verify_projection(target, state['files'])
    view._save(side, state)
    return changed, paths


def _checkout(git, directory, environment, previous, commit):
    """Validate a managed detached checkout, including the two retry boundaries."""
    link = directory/'.git'
    if not link.exists() and not link.is_symlink():
        if previous and previous.get('worktree_base'):
            raise ValueError('Environment worktree disappeared during refresh')
        return None
    if link.resolve() != link or not link.is_file() or not previous or previous['environment'] != environment:
        raise ValueError('Unexpected environment worktree')
    def run(*args, allowed=(0,)):
        return git.execute('-c','core.hooksPath=/dev/null',*args,worktree=directory,allowed=allowed)
    def value(*args):
        return run(*args).stdout.decode().strip()
    common = value('rev-parse','--path-format=absolute','--git-common-dir')
    if (Path(common).resolve() != git.directory or Path(value('rev-parse','--show-toplevel')).resolve() != directory
            or value('config','--worktree','--get','crs.environment') != environment
            or not run('symbolic-ref','-q','HEAD',allowed=(0,1)).returncode):
        raise ValueError('Unexpected environment worktree or branch')
    head = value('rev-parse','--verify','HEAD')
    base = previous.get('worktree_base', previous['commit'])
    allowed = {base}
    if previous['status'] == 'pending':
        if previous['commit'] != commit:
            raise ValueError('Finish pending worktree synchronization first')
        allowed.add(commit)
    if head not in allowed:
        raise ValueError('Environment worktree HEAD changed')
    def matches(revision):
        return not run('diff-index','--quiet','--cached',revision,'--',allowed=(0,1)).returncode
    if not matches(head) and not (commit in allowed and matches(commit)):
        raise ValueError('Environment worktree has staged edits')
    manifest = directory/snapshot.MANIFEST
    if (manifest.resolve() != manifest or not manifest.is_file()
            or manifest.read_bytes() not in [git.execute('show',rev+':'+snapshot.MANIFEST).stdout for rev in allowed]):
        raise ValueError('Environment worktree manifest was edited')
    return head


def _advance_checkout(git, directory, pending, commit):
    head = _checkout(git, directory, pending['environment'], pending, commit)
    if head is None:
        raise ValueError('Environment worktree disappeared during refresh')
    manifest = directory/snapshot.MANIFEST
    raw = git.execute('show',commit+':'+snapshot.MANIFEST).stdout
    if manifest.read_bytes() != raw:
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as temp:
            temp.write(raw)
        try:
            os.replace(temp.name, manifest)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    if head != commit:
        # Preserve the stat cache for unchanged files. Never check out or reset src.
        git.execute('read-tree','-i','-m',head,commit,worktree=directory)
        git.execute('-c','core.hooksPath=/dev/null','update-ref','--no-deref','HEAD',commit,head,worktree=directory)
    _checkout(git, directory, pending['environment'], dict(pending,status='ready',worktree_base=commit), commit)


def extension_trees(root, rows):
    return {str(root / 'cfe' / path.split('/')[-1]): row['tree']
            for path, row in rows.items() if path != 'src/cf'}


def refresh(config, main, result):
    """Retry local projection even on a Git no-op. Never publish a mixed ready marker."""
    from crs_tools.workspace.git_repository import Git
    root = config['source_directory']
    validate(config, main)
    git = Git(config['git_directory'], result['branch'])
    commit = result['commit']
    cache = Path(main['cache_directory'])
    marker = root / '.crs-sources.json'
    if (root / '.sources.sync').resolve() != root / '.sources.sync' or marker.resolve() != marker:
        raise ValueError('Unsafe environment state directory')
    with repository_cache.Cache(root / '.sources.sync').locked():
        if git.head() != commit:
            raise ValueError('Snapshot branch changed before source refresh')
        rows = snapshot.read_snapshot(git, commit, config['environment'])
        cf = rows['src/cf']
        current = repository_baseline.header(cache)
        if (any(current[k] != cf[k] for k in ('repository_id','repository_version','root_id','platform'))
                or config.get('required_baseline', current)['baseline_id'] != current['baseline_id']):
            raise ValueError('Current baseline differs from Git')
        identifier = current['baseline_id']
        state = dict(schema=1, environment=config['environment'], commit=commit, baseline_id=identifier,
                     components={k: v['tree'] for k, v in rows.items()})
        ready = dict(state, status='ready')
        previous = json.loads(marker.read_bytes()) if marker.is_file() else None
        retry = bool(result.get('local_recovery') or previous and previous['status'] == 'pending')
        pending = dict(state, status='pending', projection='started')
        checkout = _checkout(git, root.parent, config['environment'], previous, commit)
        if checkout:
            pending['worktree_base'] = checkout
        view._save(marker, pending)
        inventory = _check_inventory(cache, current, cf) if previous != ready or retry else None
        cfe = root / 'cfe'
        if cfe.resolve() != cfe:
            raise ValueError('Unsafe extension root')
        cfe.mkdir(exist_ok=True)
        changed = {}
        for path, row in rows.items():
            if path != 'src/cf':
                with timed('sources.cfe', row):
                    changed[path] = _extension(git, root, row, verify=retry)
        extensions = extension_trees(root, rows)
        binding = dict(commit=commit, tree=cf['tree'], index_sha256=cf['index_sha256'])
        with timed('rlm'):
            rlm = view.refresh(main, dict(current, analysis_inventory=inventory, verify_sources=retry,
                                          analysis_extensions=extensions, analysis_binding=binding, source_directory=root))
        if main.get('rlm'):
            result['rlm'] = rlm
        if rlm['status'] != 'ready':
            raise ValueError('Source refresh failed: ' + rlm['error'])
        if git.head() != commit or repository_baseline.header(cache)['baseline_id'] != identifier:
            raise ValueError('Source revision changed during refresh')
        if checkout:
            _advance_checkout(git, root.parent, pending, commit)
        link = dict(directory=str(git.directory), environment=config['environment'], **binding)
        if not (retry and current.get('git_xml') == link):
            baseline_publication.pin_git(cache, current, git, config['environment'], commit, cf)
        bound = repository_baseline.header(cache)
        if (git.head() != commit or bound['baseline_id'] != identifier
                or current.get('git_xml') and bound.get('git_xml') != link):
            raise ValueError('Environment binding changed during publication')
        if result.get('local_recovery'):
            checksum = repository_cache.Cache(cache).index_checksum(bound['cache_generation'])
            if not checksum or checksum != config['recovery_checksum']:
                raise ValueError('Native generation changed during publication')
        view._save(marker, ready)
        path_counts = {path: counts for path, (_, counts) in changed.items()}
        if 'path_counts' in rlm:
            path_counts['src/cf'] = rlm['path_counts']
        return dict(directory=str(root), baseline_id=identifier, extensions=len(changed),
                    extension_files_changed=sum(n for n, _ in changed.values()), path_counts=path_counts)
