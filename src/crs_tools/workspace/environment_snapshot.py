"""Publish verified, independently versioned XML snapshots in a bare Git repository."""
from hashlib import sha256
from typing import NamedTuple
import stat
import json
from pathlib import Path
import subprocess
import tempfile
import uuid
import re
from xml.etree import ElementTree as ET


def checked_path(name):
    if (not isinstance(name, str) or re.search(r'[\x00-\x1f\\:"<>|?*]', name)
            or any(not part or part.endswith((' ', '.')) or part.casefold() in
                   ('.git', '.gitmodules', '.gitattributes', '.gitignore')
                   for part in name.split('/'))):
        raise ValueError(f'Unsafe XML path: {name!r}')
    return name


def import_tree(git, directory, files, progress=None):
    """Stream only indexed files. A bad digest must never advance a source ref."""
    root = Path(directory).resolve(strict=True)
    checked = {root}
    names = sorted(checked_path(name) for name in files)
    if 'Configuration.xml' not in files or len(set(n.casefold() for n in names)) != len(names):
        raise ValueError('Missing Configuration.xml or ambiguous XML paths')
    ref = 'refs/crs-import/' + uuid.uuid4().hex
    cmd, env = git.command('-c', 'core.compression=1', 'fast-import', '--quiet', '--done')
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stderr=errors) as proc:
            try:
                with proc.stdin as pipe:
                    pipe.write(f'commit {ref}\ncommitter CRS Tools <crs-tools@localhost> 1 +0000\ndata 3\nXML\n'.encode())
                    for i, name in enumerate(names, 1):
                        rec = files[name]
                        size = rec['bytes']
                        if type(size) is not int or size < 0:
                            raise ValueError('Invalid indexed size')
                        path = root / name
                        # Reject links without resolving the same Windows ancestors for each file.
                        ancestor = path
                        pending = []
                        while ancestor not in checked:
                            pending.append(ancestor)
                            ancestor = ancestor.parent
                        for item in reversed(pending):
                            info = item.lstat()
                            branch = getattr(rec, 'branch', None)
                            if branch and item == root / branch[0]:
                                from crs_tools.storage.frozen_inputs import require_link
                                require_link(root, *branch)
                                checked.add(item)
                                continue
                            if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                                    or not (stat.S_ISREG if item == path else stat.S_ISDIR)(info.st_mode)):
                                raise ValueError('Unexpected filesystem entry: ' + name)
                            if item != path:
                                checked.add(item)
                        digest = sha256()
                        with path.open('rb') as source:
                            pipe.write(f'M 100644 inline {name}\ndata {size}\n'.encode())
                            left = size
                            while left:
                                chunk = source.read(min(left, 1024 * 1024))
                                if not chunk:
                                    raise ValueError(f'Truncated XML file: {name}')
                                digest.update(chunk)
                                pipe.write(chunk)
                                left -= len(chunk)
                            if source.read(1) or digest.hexdigest() != rec['sha256']:
                                raise ValueError(f'XML digest mismatch: {name}')
                        pipe.write(b'\n')
                        if progress and i % 5000 == 0:
                            progress(i)
                    pipe.write(b'\ndone\n')
            except BrokenPipeError:
                pass
            if proc.wait():
                errors.seek(0)
                raise ValueError('Git import failed: ' + errors.read(1200).decode(errors='replace'))
    commit = git.execute('rev-parse', '--verify', ref).stdout.decode().strip()
    try:
        return git.execute('rev-parse', commit + '^{tree}').stdout.decode().strip()
    finally:
        git.execute('update-ref', '-d', ref, commit)


MANIFEST = '.crs-snapshot.json'
BINDING = ('kind', 'path', 'profile', 'endpoint', 'repository_id', 'root_id', 'platform')


def snapshot_id(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value or not uuid.UUID(value).int:
        raise ValueError('Expected a nonzero canonical UUID')
    return value


def snapshot_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[\w-][\w.-]*', value) or value.endswith('.'):
        raise ValueError('Invalid snapshot name')
    return value


def snapshot_endpoint(value):
    from urllib.parse import urlsplit
    parts = urlsplit(value)
    if (parts.scheme not in ('tcp', 'http', 'https') or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or not parts.path.strip('/') or '\\' in value
            or any(c.isspace() for c in value)):
        raise ValueError('Snapshot requires an endpoint without credentials or query')
    return value.rstrip('/')


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


class TreeDelta(NamedTuple):
    base: str
    replacements: dict


def index_hash(files):
    return sha256(_encoded({name: (row['bytes'], row['sha256']) for name, row in files.items()})).hexdigest()


def check_root(raw, files, root_id):
    if sha256(raw).hexdigest() != files['Configuration.xml']['sha256'] or b'<!DOCTYPE' in raw.upper():
        raise ValueError('Invalid Configuration.xml')
    nodes = ET.fromstring(raw).findall('{*}Configuration')
    if len(nodes) != 1 or nodes[0].get('uuid') != snapshot_id(root_id):
        raise ValueError('Configuration.xml does not match the repository root')


def component_path(extension):
    return 'src/cf' if extension is None else 'src/cfe/' + snapshot_name(extension)


def _oid(git, *args, **kwargs):
    value = git.execute(*args, **kwargs).stdout.decode().strip()
    if not re.fullmatch('[a-f0-9]{40}', value):
        raise ValueError('Expected a SHA-1 Git object ID')
    return value


def _tree(git, entries):
    data = b''.join(f'{mode} {kind} {oid}\t{name}\0'.encode()
                    for name, (mode, kind, oid) in entries.items())
    return _oid(git, 'mktree', '-z', input=data)


def replace_blobs(git, tree, changes):
    """Rebuild only existing directories on the edited paths, without a full Git index."""
    updates = {}
    for path, data in changes.items():
        parts = checked_path(path).split('/')
        node = updates
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = _oid(git, 'hash-object', '-w', '--stdin', input=data)

    def replace(base, edits):
        entries = {}
        for item in git.execute('ls-tree', '-z', base).stdout.decode().split('\0'):
            if item:
                header, name = item.split('\t', 1)
                entries[name] = header.split()
        for name, value in edits.items():
            directory = isinstance(value, dict)
            expected = ['040000', 'tree'] if directory else ['100644', 'blob']
            if name not in entries or entries[name][:2] != expected:
                raise ValueError('Missing or mismatched historical XML path: ' + name)
            entries[name][2] = replace(entries[name][2], value) if directory else value
        return _tree(git, entries)

    return replace(tree, updates) if updates else tree


def _write_tree(git, manifest):
    cf, *extensions = manifest['components']
    src = {'cf': ('040000', 'tree', cf['tree'])}
    if extensions:
        cfe = _tree(git, {r['path'].split('/')[-1]: ('040000', 'tree', r['tree']) for r in extensions})
        src['cfe'] = ('040000', 'tree', cfe)
    blob = _oid(git, 'hash-object', '-w', '--stdin', input=_encoded(manifest) + b'\n')
    return _tree(git, {'src': ('040000', 'tree', _tree(git, src)), MANIFEST: ('100644', 'blob', blob)})


def _paths(git, tree):
    raw = git.execute('ls-tree', '-r', '-z', '--name-only', tree).stdout
    return set(raw.decode().split('\0')[:-1])


def read_snapshot(git, expected, environment):
    """Validate the existing tree without staging or writing any Git objects."""
    if not expected:
        return {}
    raw = git.execute('show', expected + ':' + MANIFEST).stdout
    meta = json.loads(raw)
    if meta.get('coverage') == 'selected-objects-only':
        snapshot_id(meta['repository_id'])
        snapshot_id(meta['repository_version'])
        if type(meta['number']) is not int or meta['number'] < 1:
            raise ValueError('Invalid pilot revision')
        return {'src/cf': meta}
    if meta.get('schema') != 1 or meta.get('environment') != environment or raw != _encoded(meta) + b'\n':
        raise ValueError('Unexpected snapshot environment')
    prior = {r['path']: r for r in meta['components']}
    if 'src/cf' not in prior or len(prior) != len(meta['components']):
        raise ValueError('Invalid component list')

    def entries(suffix):
        raw = git.execute('ls-tree', '-z', expected + suffix).stdout
        return {name: header for header, name in
                (line.split('\t', 1) for line in raw.decode().split('\0') if line)}

    root = entries('')
    src = entries(':src')
    if (set(root) != {MANIFEST, 'src'} or not root[MANIFEST].startswith('100644 blob ')
            or not root['src'].startswith('040000 tree ')
            or set(src) != ({'cf', 'cfe'} if len(prior) > 1 else {'cf'})):
        raise ValueError('Unexpected snapshot tree layout')
    actual = {'src/cf': src['cf']}
    if 'cfe' in src:
        if not src['cfe'].startswith('040000 tree '):
            raise ValueError('Unexpected extension tree')
        actual.update({component_path(name): header for name, header in entries(':src/cfe').items()})
    if actual != {path: '040000 tree ' + row['tree'] for path, row in prior.items()}:
        raise ValueError('Snapshot manifest differs from Git tree')
    for path, row in prior.items():
        if (row['kind'] != ('cf' if path == 'src/cf' else 'cfe')
                or row['coverage'] not in ('partial', 'complete')
                or type(row['number']) is not int or row['number'] < 1):
            raise ValueError('Invalid snapshot component')
        for key in ('repository_version', 'repository_id', 'root_id'):
            snapshot_id(row[key])
    return prior


def _prior(git, expected, environment, rows):
    if not expected:
        return {}, set()
    prior = read_snapshot(git, expected, environment)
    meta = prior['src/cf']
    if meta.get('coverage') == 'selected-objects-only':
        cf = rows[0]
        if (meta['repository_id'] != cf['repository_id'] or meta['platform'] != cf['platform']
                or meta['repo_path'] != cf['endpoint'].split('/', 3)[-1] or cf['number'] < meta['number']
                or (cf['number'] == meta['number']) != (cf['repository_version'] == meta['repository_version'])):
            raise ValueError('Unrelated pilot snapshot')
        return {}, _paths(git, expected) - {MANIFEST}
    if not set(prior) <= {r['path'] for r in rows}:
        raise ValueError('Configured snapshot component set changed')
    for row in rows:
        if row['path'] not in prior:
            continue
        old = prior[row['path']]
        if any(row[key] != old[key] for key in BINDING):
            raise ValueError('Component binding changed')
        if row['number'] < old['number']:
            raise ValueError('Component revision went backwards')
        if row['repository_version'] == old['repository_version'] or row['number'] == old['number']:
            if dict(row, tree=old['tree']) != old:
                raise ValueError('Inconsistent snapshot for the same revision')
    return prior, set()


class StagedTree(NamedTuple):
    oid: str


def stage_component(git, source, old, stage=import_tree):
    """Import one component without publishing the environment branch."""
    row, folder, files = source
    if isinstance(folder, StagedTree):
        return folder.oid
    if isinstance(folder, TreeDelta):
        extension = row['kind'] == 'cfe'
        if (not old or folder.base != old['tree'] or any(old[k] != row[k] for k in BINDING)
                or row['coverage'] != ('complete' if extension else 'partial')
                or (extension and old['coverage'] != row['coverage'])
                or (extension and ('ConfigDumpInfo.xml' not in folder.replacements or len(folder.replacements) < 2))
                or files.keys() != _paths(git, folder.base) or index_hash(files) != row['index_sha256']):
            raise ValueError('Module delta differs from snapshot inventory')
        for name, raw in folder.replacements.items():
            module = checked_path(name).endswith('.bsl') or (extension and name == 'ConfigDumpInfo.xml')
            if (not module or name not in files
                    or len(raw) != files[name]['bytes'] or sha256(raw).hexdigest() != files[name]['sha256']):
                raise ValueError('Invalid module replacement')
        return git.tree(folder.replacements, base=folder.base)
    return stage(git, folder, files)


def projection_identity(row):
    return [row[k] for k in ('repository_id', 'root_id', 'platform', 'repository_version',
                             'tree', 'index_sha256')]


def removal_digest(before, after, removed):
    # Bind the verified native delta to both CF projections, including on resume.
    transition = [projection_identity(before), projection_identity(after), sorted(removed)]
    return sha256(_encoded(transition)).hexdigest()


def _commit(git, environment, components, parent, *, revision=None):
    rows = [components[path] for path in sorted(components)]
    tree = _write_tree(git, dict(schema=1, environment=environment, components=rows))
    options = {}
    if revision is None:
        message = environment + ' ' + ', '.join(f"{r['path']} #{r['number']}" for r in rows)
    else:
        from crs_tools.workspace.revision_history import commit_metadata
        message, options['author'] = commit_metadata(*revision)
    parents = ['-p', parent] if parent else []
    return _oid(git, 'commit-tree', tree, *parents, input=(message + '\n').encode(), **options)


def _membership_changes(git, before, after):
    """Names in exactly one of two trees. Renames must count as removal and addition."""
    raw = git.execute('diff-tree', '-r', '-z', '--no-renames', '--no-commit-id', '--name-only',
                      '--diff-filter=AD', before, after, '--').stdout
    return set(raw.decode().split('\0')[:-1])


def _chain(git, environment, prior, final, parent, steps, commits):
    current = dict(prior)
    additions = final.keys() - prior.keys()
    if additions or not steps:
        if steps:
            current.update({path: final[path] for path in additions})
        else:
            current = final
        parent = _commit(git, environment, current, parent)
        commits.append(dict(commit=parent, kind='snapshot'))
    # A partial projection may only drop paths already covered by the verified
    # final removal proof. A transient gap must not masquerade as a deletion.
    partial_paths = None
    for path, entry, intermediate in steps:
        previous = current[path]
        row = intermediate if intermediate is not None else final[path]
        if (row['number'] != previous['number'] + 1 or row['number'] != entry['number']
                or row['repository_version'] != entry['repository_version']
                or any(row[k] != previous[k] for k in BINDING)):
            raise ValueError('Revision differs from component history: ' + path)
        if path == 'src/cf' and row['coverage'] == 'partial' and intermediate is not None:
            # Compare every step to the same starting tree. Only paths whose
            # membership differs at the endpoints may change membership mid-chain.
            initial = prior[path]['tree']
            if partial_paths is None:
                partial_paths = _membership_changes(git, initial, final[path]['tree'])
            if not _membership_changes(git, initial, row['tree']) <= partial_paths:
                raise ValueError('Unverified intermediate partial XML removal at revision ' + str(row['number']))
        current[path] = row
        parent = _commit(git, environment, current, parent, revision=(row, entry))
        commits.append(dict(commit=parent, kind='revision', path=path, number=row['number'],
                            repository_version=row['repository_version']))
    if current != final:
        raise ValueError('Incomplete environment revision chain')
    return parent


def publish(git, environment, sources, *, expected, removal_sha256=None, stage=import_tree, recheck=None,
            steps=(), commits=None):
    """Publish a complete component set, with one compare-and-swap on the source ref."""
    if git.source_branch != 'storage/' + snapshot_name(environment):
        raise ValueError('Wrong environment branch')
    if expected is not None and not re.fullmatch('[0-9a-f]{40}', expected):
        raise ValueError('Invalid expected tip')
    if git.head() != expected:
        raise ValueError('Snapshot branch changed')
    sources = sorted(sources, key=lambda source: source[0]['path'])
    rows = [dict(source[0]) for source in sources]
    if not rows or rows[0]['path'] != 'src/cf':
        raise ValueError('A main configuration is required')
    for key in ('path', 'profile', 'endpoint', 'repository_id'):
        if len({r[key].casefold() for r in rows}) != len(rows):
            raise ValueError('Duplicate component ' + key)
    prior, legacy = _prior(git, expected, environment, rows)
    for row, (_, folder, files) in zip(rows, sources):
        path = row['path']
        old = prior.get(path)
        if old and row['repository_version'] == old['repository_version']:
            row['tree'] = old['tree']
            continue
        if row['coverage'] == 'partial' and not isinstance(folder, TreeDelta):
            before = _paths(git, old['tree']) if old else legacy if path == 'src/cf' else set()
            removed = before - files.keys()
            if removed and (path != 'src/cf' or not old or not isinstance(folder, StagedTree)
                            or removal_sha256 != removal_digest(old, dict(row, tree=folder.oid), removed)):
                raise ValueError('Partial snapshot requires confirmed deletion evidence')
        row['tree'] = stage_component(git, (row, folder, files), old, stage)
    if prior and all(row == prior.get(row['path']) for row in rows):
        if git.head() != expected:
            raise ValueError('Snapshot branch changed')
        return expected
    commit = _chain(git, environment, prior, {r['path']: r for r in rows}, expected,
                    steps, commits if commits is not None else [])
    if recheck is not None:
        recheck()
    git.execute('update-ref', git.source_ref, commit, expected or '0' * 40)
    return commit
