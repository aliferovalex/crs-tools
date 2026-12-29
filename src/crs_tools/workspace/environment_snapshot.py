"""Publish verified, independently versioned XML snapshots in a bare Git repository."""
from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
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


def _identity(row):
    size, checksum = row['bytes'], row['sha256']
    # Equal Python values such as 1, True and 1.0 encode differently.
    if type(size) is not int or type(checksum) is not str:
        raise ValueError('Invalid file inventory entry')
    return size, checksum


class _Block(NamedTuple):
    names: tuple
    rows: tuple
    encoded: bytes


def _block(names, rows):
    return _Block(names, rows, _encoded(dict(zip(names, rows)))[1:-1])


@dataclass(frozen=True, slots=True, eq=False)
class HistoryInventory(Mapping):
    """Only immutable paths and value tuples survive a verified CF history step."""
    parts: tuple
    ends: tuple
    count: int

    def __len__(self):
        return self.count

    def __iter__(self):
        for part in self.parts:
            yield from part.names

    def __getitem__(self, path):
        i = bisect_left(self.ends, path)
        if i < len(self.parts):
            part = self.parts[i]
            offset = bisect_left(part.names, path)
            if part.names[offset] == path:
                size, checksum = part.rows[offset]
                return MappingProxyType(dict(bytes=size, sha256=checksum))
        raise KeyError(path)

    def reused_paths(self, wanted):
        """Keep only potential blob matches, not a second index of the whole tree."""
        known = {}
        for part in self.parts:
            for path, (_, checksum) in zip(part.names, part.rows):
                if checksum in wanted:
                    known[checksum] = path
            if len(known) == len(wanted):
                break
        return known


def _split(names, rows):
    # Balance a large batch so the last new block is not a tiny remainder.
    count = (len(names) + 767) // 768
    for i in range(count):
        start, stop = len(names)*i//count, len(names)*(i+1)//count
        yield _block(names[start:stop], rows[start:stop])


def _updated_parts(files, updates, removed):
    if removed & updates.keys():
        raise ValueError('Conflicting file inventory operations')
    grouped = {}
    for path in updates.keys() | removed:
        if type(path) is not str:
            raise ValueError('Invalid file inventory path')
        i = min(bisect_left(files.ends, path), max(0, len(files.parts)-1))
        grouped.setdefault(i, []).append(path)
    parts = []
    for i, part in enumerate(files.parts or (_Block((), (), b''),)):
        if i not in grouped:
            parts.append(part)
            continue
        rows = dict(zip(part.names, part.rows))
        for path in grouped[i]:
            if path in removed:
                if path not in rows:
                    raise ValueError('Missing removed inventory path: '+path)
                del rows[path]
            else:
                rows[path] = _identity(updates[path])
        names = tuple(sorted(rows))
        values = tuple(rows[name] for name in names)
        if names == part.names and values == part.rows:
            parts.append(part)
        elif names:
            # Delay encoding an underfull block until its neighbour is known.
            if len(names) < 256 and len(names) < len(part.names):
                parts.append(_Block(names, values, b''))
            else:
                parts.extend(_split(names, values))
    i = 0
    while i < len(parts):
        if parts[i].encoded:
            i += 1
            continue
        if len(parts) == 1:
            parts[0] = _block(parts[0].names, parts[0].rows)
            break
        i = max(0, i-1)
        a, b = parts[i:i+2]
        names, rows = a.names+b.names, a.rows+b.rows
        if len(names) < 256 and len(parts) > 2:
            parts[i:i+2] = [_Block(names, rows, b'')]
        else:
            parts[i:i+2] = _split(names, rows)
    return tuple(parts)


class IndexBlocks:
    """One trusted immutable inventory per series. Arbitrary mappings are checked each time."""

    def __init__(self):
        self._paths = {}
        self._blocks = []
        self._current = None
        self._binding = None
        self._states = ()

    def freeze(self, files):
        names = sorted(files)
        parts = []
        for i in range(0, len(names), 512):
            group = tuple(names[i:i+512])
            if any(type(p) is not str for p in group):
                raise ValueError('Invalid file inventory path')
            parts.append(_block(group, tuple(_identity(files[p]) for p in group)))
        return self._install(tuple(parts))

    def _install(self, parts):
        old = self._current
        first = 0
        if old is not None:
            for left, right in zip(old.parts, parts):
                if left is not right:
                    break
                first += 1
        states = list(self._states[:first])
        digest = states[-1].copy() if states else sha256(b'{')
        for part in parts[first:]:
            if states:
                digest.update(b',')
            digest.update(part.encoded)
            states.append(digest.copy())
        digest.update(b'}')
        self._states = tuple(states)
        self._checksum = digest.hexdigest()
        self._binding = None
        self._current = HistoryInventory(parts, tuple(p.names[-1] for p in parts),
                                         sum(len(p.names) for p in parts))
        return self._current

    def advance(self, files, updates, removed):
        if files is not self._current or type(files) is not HistoryInventory:
            raise ValueError('Foreign history inventory')
        if not updates and not removed:
            return files
        return self._install(_updated_parts(files, updates, removed))

    @staticmethod
    def _key(tree, meta):
        return (tree, *(meta.get(k) for k in BINDING), meta.get('repository_version'),
                meta.get('number'), meta.get('coverage'), meta['files'], meta['index_sha256'])

    def bind(self, files, tree, meta):
        if files is not self._current or len(files) != meta['files'] or self._checksum != meta['index_sha256']:
            raise ValueError('Historical CF inventory differs from Git')
        self._binding = self._key(tree, meta)

    def confirmed(self, files, tree, meta):
        return (type(files) is HistoryInventory and files is self._current
                and self._binding == self._key(tree, meta))

    def digest(self, files):
        if files is self._current and type(files) is HistoryInventory:
            return self._checksum
        if self._paths.keys() != files.keys():
            paths = sorted(files)
            self._paths = dict.fromkeys(paths)
            self._blocks = [(paths[i:i + 512], None, None) for i in range(0, len(paths), 512)]

        digest = sha256(b'{')
        for i, (names, previous, encoded) in enumerate(self._blocks):
            rows = []
            for name in names:
                rows.append(_identity(files[name]))
            if rows != previous:
                encoded = _encoded(dict(zip(names, rows)))[1:-1]
                self._blocks[i] = names, rows, encoded
            if i:
                digest.update(b',')
            digest.update(encoded)
        digest.update(b'}')
        return digest.hexdigest()


def index_hash(files, *, blocks=None):
    if blocks is not None:
        return blocks.digest(files)
    return sha256(_encoded({name: (row['bytes'], row['sha256']) for name, row in files.items()})).hexdigest()


def matches_inventory(files, component, *, blocks=None):
    return (len(files) == component['files']
            and index_hash(files, blocks=blocks) == component['index_sha256'])


def check_root(raw, files, root_id):
    if sha256(raw).hexdigest() != files['Configuration.xml']['sha256'] or b'<!DOCTYPE' in raw.upper():
        raise ValueError('Invalid Configuration.xml')
    nodes = ET.fromstring(raw).findall('{*}Configuration')
    if len(nodes) != 1 or nodes[0].get('uuid') != snapshot_id(root_id):
        raise ValueError('Configuration.xml does not match the repository root')


def component_path(extension):
    return 'src/cf' if extension is None else 'src/cfe/' + snapshot_name(extension)


def _oid(git, *args, **kwargs):
    return _object_id(git.execute(*args, **kwargs).stdout.decode().strip())


def _object_id(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{40}', value) or value == '0' * 40:
        raise ValueError('Expected a SHA-1 Git object ID')
    return value


def _tree(git, entries):
    data = b''.join(f'{mode} {kind} {oid}\t{name}\0'.encode()
                    for name, (mode, kind, oid) in entries.items())
    return _oid(git, 'mktree', '-z', input=data)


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


def _prior(git, expected, environment, rows, *, completion=None):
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
            if completion and row['path'] == 'src/cf':
                if (old['coverage'] != 'partial' or row['coverage'] != 'complete'
                        or completion['origin_commit'] != expected or completion['environment'] != environment
                        or row['index_sha256'] != completion['index_sha256'] or row['files'] < old['files']
                        or dict(row, tree=old['tree'], coverage='partial', files=old['files'],
                                index_sha256=old['index_sha256']) != old):
                    raise ValueError('Invalid same-version completion')
            elif dict(row, tree=old['tree']) != old:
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


def membership_digest(before, after, added, removed):
    transition = [[*projection_identity(row), row['number'], row['coverage']] for row in (before, after)]
    transition.extend([sorted(added), sorted(removed)])
    return sha256(_encoded(transition)).hexdigest()


def staged_membership(git, origin, before, source, evidence):
    """Bind the final move to a stable series prefix and its verified aggregate removal."""
    meta, tree, files = source
    after = dict(meta, tree=tree.oid)
    paths = _paths(git, before['tree'])
    removed = paths - files.keys()
    if (origin['files'] != before['files'] or len(paths) != before['files']
            or removal_digest(origin, after, removed) != evidence):
        raise ValueError('Final CF removal differs from staged evidence')
    return membership_digest(before, after, files.keys() - paths, removed)


def _membership_changes(git, pairs):
    """Parse each unique ordered pair, including repeated or empty trees."""
    requests = {(a,b): f'{_object_id(a)} {_object_id(b)}\n'.encode() for a,b in pairs}
    raw = git.execute('diff-tree', '--stdin', '-r', '-z', '--no-renames', '--name-status',
                      '--diff-filter=AD', input=b''.join(requests.values())).stdout
    result = {}
    pos = 0
    for tree, header in requests.items():
        if not raw.startswith(header, pos):
            raise ValueError('Missing Git tree comparison')
        pos += len(header)
        changes = result[tree] = {}
        while raw[pos:pos+2] in (b'A\0', b'D\0'):
            end = raw.index(b'\0', pos+2)
            name = checked_path(raw[pos+2:end].decode())
            if name in changes:
                raise ValueError('Repeated path in Git tree comparison')
            changes[name] = raw[pos:pos+1]
            pos = end+1
    if pos != len(raw):
        raise ValueError('Unexpected Git tree comparison')
    return result


def _cf_history(git, prior, final, steps, staged, removal_sha256):
    path = 'src/cf'
    chain = [(entry, row or final[path]) for key, entry, row in steps if key == path]
    if staged is None and len(chain) < 2 and not (chain and chain[0][0].get('membership_sha256')):
        return
    old, new = prior[path], final[path]
    pairs = [(old['tree'], new['tree'])]
    before = old
    for _, row in chain:
        pairs.append((before['tree'], row['tree']))
        before = row
    changes = _membership_changes(git, pairs)
    allowed = changes[pairs[0]]
    if staged is not None:
        removed = {name for name, kind in allowed.items() if kind == b'D'}
        if removed and removal_sha256 != removal_digest(old, new, removed):
            raise ValueError('Partial snapshot requires confirmed deletion evidence')
        added = allowed.keys() - removed
        if (len(staged) != new['files'] or len(staged) != old['files'] + len(added) - len(removed)
                or not added <= staged.keys() or not removed.isdisjoint(staged)):
            raise ValueError('Partial snapshot differs from staged paths')
    before = old
    for (entry, row), pair in zip(chain, pairs[1:]):
        delta = changes[pair]
        removed = {name for name, kind in delta.items() if kind == b'D'}
        added = delta.keys() - removed
        proof = entry.get('membership_sha256')
        if (row['coverage'] != before['coverage'] or row['files'] != before['files'] + len(added) - len(removed)
                or (proof is None and delta and row is not new)
                or (proof is not None and proof != membership_digest(before, row, added, removed))
                or (proof is None and any(allowed.get(p) != kind for p, kind in delta.items()))):
            raise ValueError('Unverified intermediate ' + row['coverage'] +
                             ' XML removal at revision ' + str(row['number']))
        before = row


def _snapshots(prior, final, steps):
    """Yield the complete environment at each step, before writing any Git refs."""
    current = dict(prior)
    additions = final.keys() - prior.keys()
    if additions or not steps:
        current.update({path: final[path] for path in additions} if steps else final)
        yield current, None
    for path, entry, intermediate in steps:
        previous = current[path]
        row = intermediate if intermediate is not None else final[path]
        if (row['number'] != previous['number'] + 1 or row['number'] != entry['number']
                or row['repository_version'] != entry['repository_version']
                or any(row[k] != previous[k] for k in BINDING)):
            raise ValueError('Revision differs from component history: ' + path)
        current[path] = row
        yield current, (row, entry)
    if current != final:
        raise ValueError('Incomplete environment revision chain')


def _chain(git, environment, prior, final, parent, steps):
    """Import existing component trees and inline manifests without updating storage/*."""
    from crs_tools.workspace.revision_history import commit_metadata
    committer = git.execute('var', 'GIT_COMMITTER_IDENT').stdout.rstrip(b'\n')
    ref = 'refs/crs-import/' + uuid.uuid4().hex
    data = bytearray()
    trees = set()
    commits = []
    for mark, (components, revision) in enumerate(_snapshots(prior, final, steps), 1):
        rows = [components[path] for path in sorted(components)]
        manifest = _encoded(dict(schema=1, environment=environment, components=rows)) + b'\n'
        data.extend(f'commit {ref}\nmark :{mark}\n'.encode())
        if revision is None:
            message = environment + ' ' + ', '.join(f"{r['path']} #{r['number']}" for r in rows)
            commits.append(dict(kind='snapshot'))
        else:
            row, entry = revision
            message, author = commit_metadata(row, entry)
            data.extend(_author(*author))
            commits.append(dict(kind='revision', path=row['path'], number=row['number'],
                                repository_version=row['repository_version']))
        message = (message + '\n').encode()
        data.extend(b'committer ' + committer + b'\n')
        data.extend(f'data {len(message)}\n'.encode() + message + b'\n')
        if mark == 1 and parent:
            data.extend(f'from {parent}\n'.encode())
        data.extend(b'deleteall\n')
        for component in rows:
            path = component['path']
            if path != 'src/cf' and path != component_path(path.split('/')[-1]):
                raise ValueError('Invalid component path')
            tree = _object_id(component['tree'])
            trees.add(tree)
            data.extend(f'M 040000 {tree} {path}\n'.encode())
        data.extend(f'M 100644 inline {MANIFEST}\ndata {len(manifest)}\n'.encode())
        data.extend(manifest + f'\n\nget-mark :{mark}\n'.encode())
    # reset forgets the private ref before fast-import writes its refs at "done".
    data.extend(f'reset {ref}\n\ndone\n'.encode())
    ids = sorted(trees)
    types = git.execute('cat-file', '--batch-check=%(objectname) %(objecttype)',
                        input=''.join(t+'\n' for t in ids).encode()).stdout
    if types != ''.join(t+' tree\n' for t in ids).encode():
        raise ValueError('Expected existing Git component trees')
    result = git.execute('fast-import', '--quiet', '--done', input=bytes(data)).stdout.splitlines()
    if len(result) != len(commits) or len(set(result)) != len(commits):
        raise ValueError('Incomplete Git revision chain')
    for item, oid in zip(commits, result):
        item['commit'] = _object_id(oid.decode('ascii'))
    return commits


def _author(name, email, date):
    from datetime import datetime
    stamp = datetime.fromisoformat(date)
    if re.search(r'[<>\x00-\x1f\x7f]', name + email):
        raise ValueError('Invalid Git revision author')
    return f'author {name} <{email}> {int(stamp.timestamp())} {stamp:%z}\n'.encode()


def publish(git, environment, sources, *, expected, removal_sha256=None, stage=import_tree, recheck=None,
            steps=(), commits=None, completion=None, before_update=None):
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
    prior, legacy = _prior(git, expected, environment, rows, completion=completion)
    if completion:
        _, target, files = sources[0]
        if (steps or not isinstance(target, StagedTree) or target.oid != completion['tree']
                or 'ConfigDumpInfo.xml' not in files or index_hash(files) != completion['index_sha256']
                or not _paths(git, prior['src/cf']['tree']) <= files.keys()
                or any(dict(r, tree=prior[r['path']]['tree']) != prior[r['path']] for r in rows[1:])):
            raise ValueError('Unverified Git coverage transition')
    staged = None
    for row, (_, folder, files) in zip(rows, sources):
        path = row['path']
        old = prior.get(path)
        if old and row['repository_version'] == old['repository_version'] and not (completion and path == 'src/cf'):
            row['tree'] = old['tree']
            continue
        if path == 'src/cf' and old and isinstance(folder, StagedTree) and row['coverage'] == 'partial':
            staged = files
        elif row['coverage'] == 'partial' and not isinstance(folder, TreeDelta):
            before = _paths(git, old['tree']) if old else legacy if path == 'src/cf' else set()
            if before - files.keys():
                raise ValueError('Partial snapshot requires confirmed deletion evidence')
        row['tree'] = stage_component(git, (row, folder, files), old, stage)
    if prior and all(row == prior.get(row['path']) for row in rows):
        if git.head() != expected:
            raise ValueError('Snapshot branch changed')
        return expected
    final = {r['path']: r for r in rows}
    _cf_history(git, prior, final, steps, staged, removal_sha256)
    chain = _chain(git, environment, prior, final, expected, steps)
    commit = chain[-1]['commit']
    if recheck is not None:
        recheck()
    if before_update is not None:
        before_update(commit)
    git.execute('update-ref', git.source_ref, commit, expected or '0' * 40)
    if commits is not None:
        commits.extend(chain)
    return commit
