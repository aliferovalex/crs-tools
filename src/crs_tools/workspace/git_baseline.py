"""Use the exact published component, independent of branch tips and worktrees."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
import re

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.storage.frozen_inputs import frozen_bytes, checked_bytes
from crs_tools.workspace.git_repository import Git


_verified_blobs = ContextVar('verified_git_blobs', default=None)


@contextmanager
def inventory_scope():
    """Only share hashes computed from immutable Git blobs in this one sync."""
    token = _verified_blobs.set({})
    try:
        yield
    finally:
        _verified_blobs.reset(token)


def _oid(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{40}', value):
        raise ValueError('Invalid Git XML identity')
    return value


def _stage_ref(identity):
    if not re.fullmatch('[a-f0-9]{32}', identity):
        raise ValueError('Invalid staging identity')
    return 'refs/crs/xml-trees/' + identity


class Tree:
    """A fixed component tree shared by the baseline and source projection."""
    def __init__(self, git, tree):
        self.git = git
        self.tree = _oid(tree)

    def blob(self, name):
        return self.git.execute('cat-file', 'blob', self.tree + ':' + snapshot.checked_path(name)).stdout

    def verify_files(self, files, names):
        """Check selected immutable blobs without retaining large XML in memory."""
        entries = self.git.entries(self.tree, names)
        if entries.keys() != set(names):
            raise ValueError('Missing required Git XML file')
        actual = self._read_inventory({}, list(entries.items()), None)
        for name, row in actual.items():
            if name not in files or any(files[name][key] != value for key, value in row.items()):
                raise ValueError('Frozen XML inventory differs from Git: '+name)

    def read_files(self, files, consume):
        if len(files) <= 1:
            for name, row in files.items():
                consume(name, frozen_bytes(self, name, row))
            return
        names = [snapshot.checked_path(name) for name in files]
        entries = self.git.entries(self.tree, names)
        if entries.keys() != files.keys():
            raise ValueError('Git selection differs from the frozen inventory')

        def verified(name, pipe, size):
            row = files[name]
            if size != row['bytes']:
                raise ValueError('Frozen source file size changed: ' + name)
            consume(name, checked_bytes(name, row, pipe.read(size)))

        self.git.read_blobs(entries.items(), verified)

    def inventory(self, target=None, *, previous=None, observe=None):
        """Rebuild the SHA-256 inventory without checking out a second XML directory."""
        entries = []
        hashes = _verified_blobs.get() if target is None and previous is None else None
        if observe and (previous is not None or target is not None):
            raise ValueError('Observation requires a complete inventory')
        paths = set()
        files = {}
        for record in self.git.execute('ls-tree', '-rlz' if previous else '-rz', self.tree).stdout.split(b'\0'):
            if not record:
                continue
            header, path = record.split(b'\t', 1)
            mode, kind, oid, *size = header.split()
            name = snapshot.checked_path(path.decode())
            if mode != b'100644' or kind != b'blob' or name.casefold() in paths:
                raise ValueError('Unexpected saved XML entry')
            paths.add(name.casefold())
            if target is None and previous and name in previous:
                files[name] = dict(bytes=int(size[0]), sha256=previous[name])
                continue
            if hashes is not None and oid in hashes and not (observe and observe[0](name)):
                length, digest = hashes[oid]
                files[name] = dict(bytes=length, sha256=digest)
            else:
                entries.append((name, oid))

        return self._read_inventory(files, entries, hashes, target, observe)

    def inventory_after(self, before, previous):
        """Apply Git's changes to the verified inventory of the exact preceding tree."""
        changed = self.changed(before)
        if not changed:
            return dict(previous)
        entries = self.git.entries(self.tree, changed)
        removed = changed - entries.keys()
        if not entries.keys() <= changed or not removed <= previous.keys():
            raise ValueError('Unexpected saved XML delta')
        files = dict(previous)
        for name in changed:
            files.pop(name, None)
        if len({name.casefold() for name in files.keys() | entries.keys()}) != len(files) + len(entries):
            raise ValueError('Ambiguous saved XML paths')
        return self._read_inventory(files, list(entries.items()), _verified_blobs.get())

    def _read_inventory(self, files, entries, hashes, target=None, observe=None):
        def record(name, pipe, size):
            remaining = size
            digest = sha256()
            capture = bytearray() if observe and observe[0](name) else None
            output = None
            if target is not None:
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                output = path.open('xb')
            try:
                while remaining:
                    chunk = pipe.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError('Truncated saved XML blob')
                    digest.update(chunk)
                    if capture is not None:
                        capture.extend(chunk)
                    if output:
                        output.write(chunk)
                    remaining -= len(chunk)
            finally:
                if output:
                    output.close()
            files[name] = dict(bytes=size, sha256=digest.hexdigest())
            if capture is not None:
                observe[1](name, capture)

        self.git.read_blobs(entries, record)
        if hashes is not None:
            for name, oid in entries:
                hashes[oid] = files[name]['bytes'], files[name]['sha256']
        return files

    def changed(self, before):
        paths = self.git.execute('diff-tree', '-r', '--no-renames', '--ignore-submodules=none', '--name-only', '-z',
                                 _oid(before), self.tree, '--').stdout.decode()
        return {snapshot.checked_path(p) for p in paths.split('\0') if p}


class Source(Tree):
    def __init__(self, manifest):
        pin = manifest['git_xml']
        directory = Path(pin['directory'])
        if (manifest.get('workspace_layout') != 'git' or manifest.get('kind', 'complete') not in ('partial', 'complete')
                or not directory.is_absolute() or directory.resolve(strict=True) != directory):
            raise ValueError('Invalid Git XML baseline')
        super().__init__(Git(directory), pin['tree'])
        if pin.get('commit') is None:
            if snapshot._oid(self.git, 'rev-parse', '--verify', _stage_ref(manifest['baseline_id'])) != self.tree:
                raise ValueError('Git staging tree changed')
        else:
            commit = _oid(pin['commit'])
            if self.git.execute('cat-file', '-t', commit).stdout.strip() != b'commit':
                raise ValueError('Expected immutable Git commit')
            row = snapshot.read_snapshot(self.git, commit, pin['environment'])['src/cf']
            if (row['tree'] != self.tree or row['index_sha256'] != pin['index_sha256']
                    or row['files'] != manifest['file_count'] or row['coverage'] != manifest.get('kind', 'complete')
                    or any(row[k] != manifest[k] for k in ('platform','repository_id','repository_version','root_id'))):
                raise ValueError('Git component differs from the frozen baseline')


def history_inventory(row, source, data, *, stable):
    """Consume only the inventory bound to the immediate CF predecessor."""
    series, previous = row['series'], row['preceding']
    stream = series['git_history']
    if source.git.directory != stream.git.directory:
        raise ValueError('Historical CF belongs to another Git repository')
    before = stream.view(previous['tree'])
    restored = series.pop('restored_inventory', None)
    cached = series.pop('cf_inventory', None)
    blocks = series.get('index_blocks')
    if restored is None and cached is not None and blocks and blocks.confirmed(cached, before.tree, previous):
        return before, cached

    series.pop('stable_paths', None)
    series.pop('index_blocks', None)
    data.pop('bodies', None)
    if restored and restored[0] == before.tree:
        files = restored[1]
    elif 'files' in data:
        files = before.inventory_after(source.tree, data['files'])
    else:
        files = before.inventory()
    if stable and files.keys() != data['files'].keys():
        raise ValueError('Historical CF membership changed')
    blocks = snapshot.IndexBlocks()
    files = blocks.freeze(files)
    blocks.bind(files, before.tree, previous)
    series['index_blocks'] = blocks
    return before, files


def history_component(row, args, projected, files, coverage):
    series = row['series']
    binding = dict(row['preceding'], repository_version=row['repository_version'])
    blocks = series['index_blocks']
    if type(files) is not snapshot.HistoryInventory:
        files = blocks.freeze(files)
    result = component(**args, binding=binding, directory=projected, files=files,
                       coverage=coverage, index_blocks=blocks)
    blocks.bind(files, projected.tree, result[0])
    series['cf_inventory'] = files
    return result


def component(*, profile, endpoint, binding, number, directory, files, coverage, extension=None, index_blocks=None):
    """Describe a verified export. Only an explicit subset of its binding goes to Git."""
    if coverage not in ('partial', 'complete') or type(number) is not int or number < 1:
        raise ValueError('Invalid coverage or repository version number')
    if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', binding['platform']):
        raise ValueError('Invalid platform')
    kind = 'cf' if extension is None else 'cfe'
    path = snapshot.component_path(extension)
    if isinstance(directory, Tree):
        folder = snapshot.StagedTree(directory.tree)
        raw = directory.blob('Configuration.xml')
    else:
        folder = Path(directory)
        raw = (folder / 'Configuration.xml').read_bytes()
    snapshot.check_root(raw, files, binding['root_id'])
    row = dict(kind=kind, path=path, profile=snapshot.snapshot_name(profile), endpoint=snapshot.snapshot_endpoint(endpoint),
               repository_id=snapshot.snapshot_id(binding['repository_id']), root_id=binding['root_id'],
               platform=binding['platform'], repository_version=snapshot.snapshot_id(binding['repository_version']),
               number=number, coverage=coverage, files=len(files), index_sha256=snapshot.index_hash(files, blocks=index_blocks))
    return row, folder, files


def source(folder, manifest):
    return Source(manifest) if 'git_xml' in manifest else folder / 'xml'


def _stage(git, environment, identity, tree, files):
    pin = dict(directory=str(git.directory), environment=environment, tree=_oid(tree),
               commit=None, index_sha256=snapshot.index_hash(files))
    git.execute('update-ref', '--no-deref', _stage_ref(identity), tree, '0'*40)
    return pin


def discard(identity, staged):
    git = Git(staged['directory'])
    git.execute('update-ref', '--no-deref', '-d', _stage_ref(identity), _oid(staged['tree']), allowed=(0,1,128))


def initial(settings, identity, xml, files):
    git = Git(settings['git_directory'])
    git.initialize()
    tree = snapshot.import_tree(git, xml, files)
    return _stage(git, settings['environment'], identity, tree, files)


def stage(source, basis, before, changes, files, identity, target_version):
    """Keep the incoming tree reachable even if Git publication is interrupted."""
    pin = basis['git_xml']
    if (snapshot.index_hash(before) != pin['index_sha256']
            or snapshot._paths(source.git, source.tree) != before.keys()
            or len({snapshot.checked_path(p).casefold() for p in files}) != len(files)):
        raise ValueError('Unexpected Git baseline inventory')
    removed = before.keys() - files.keys()
    tree = source.git.tree(changes, base=source.tree, removed=removed) if changes or removed else source.tree
    if snapshot._paths(source.git, tree) != files.keys():
        raise ValueError('Incomplete staged XML tree')
    origin, previous, deleted = _publication_base(basis, before, files, removed)
    staged = _stage(source.git, pin['environment'], identity, tree, files)
    if origin:
        staged['origin_commit'] = origin
    if deleted:
        current = dict(previous, tree=tree, index_sha256=staged['index_sha256'],
                       repository_version=target_version)
        staged['removal_sha256'] = snapshot.removal_digest(previous, current, deleted)
    return staged


def _publication_base(basis, before, files, removed):
    pin = basis['git_xml']
    prior = dict(basis, tree=pin['tree'], index_sha256=pin['index_sha256'])
    origin = pin.get('origin_commit')
    if pin['commit'] or not origin:
        return pin['commit'], prior, removed

    # Another revision arrived after staging. Git may have advanced before
    # source projection finished, or may still be at the original commit.
    git = Git(pin['directory'], 'storage/' + snapshot.snapshot_name(pin['environment']))
    head = git.head()
    published = snapshot.read_snapshot(git, head, pin['environment']).get('src/cf')
    if not published:
        raise ValueError('Missing published Git baseline')
    if head != origin:
        if snapshot.projection_identity(published) != snapshot.projection_identity(prior):
            raise ValueError('Published Git baseline changed during staged update')
        return head, prior, removed
    paths = snapshot._paths(git, published['tree'])
    missing = paths - before.keys()
    if missing and pin.get('removal_sha256') != snapshot.removal_digest(published, prior, missing):
        raise ValueError('Invalid pending deletion evidence')
    return head, published, paths - files.keys()
