"""Pin verified exports in the local bare Git repository until publication."""
from hashlib import sha256
import json
import re
import subprocess
import tempfile
from xml.etree import ElementTree as ET

import environment_snapshot as snapshot


def _verification(proof):
    """Keep only the exporter's public counters and mode, never its settings."""
    return {k: proof[k] for k in ('mode', 'changed_files', 'delta_metadata_bytes', 'records', 'recompressed')
            if k in proof and (type(proof[k]) is int or (k == 'mode' and proof[k] == 'module_delta'))}


def _inventory(git, tree, *, target=None, previous=None):
    """Rebuild the SHA-256 inventory without checking out a second XML directory."""
    entries = []
    paths = set()
    files = {}
    for record in git.execute('ls-tree', '-rlz' if previous else '-rz', tree).stdout.split(b'\0'):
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
        entries.append((name, oid))

    if not entries:
        return files
    cmd, env = git.command('cat-file', '--batch')
    # Feed only IDs through the temporary file. The XML can be several GiB.
    with tempfile.TemporaryFile() as batch:
        batch.writelines(oid + b'\n' for _, oid in entries)
        batch.seek(0)
        with subprocess.Popen(cmd, env=env, stdin=batch, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            with proc.stdout as pipe:
                for name, oid in entries:
                    header = pipe.readline().split()
                    if len(header) != 3 or header[:2] != [oid, b'blob']:
                        raise ValueError('Missing saved XML blob')
                    remaining = size = int(header[2])
                    digest = sha256()
                    output = None
                    if target is not None:
                        path = target / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        output = path.open('xb')
                    try:
                        while remaining > 0:
                            chunk = pipe.read(min(remaining, 1024 * 1024))
                            if not chunk:
                                raise ValueError('Truncated saved XML blob')
                            digest.update(chunk)
                            if output:
                                output.write(chunk)
                            remaining -= len(chunk)
                    finally:
                        if output:
                            output.close()
                    if pipe.read(1) != b'\n':
                        raise ValueError('Invalid saved XML blob')
                    files[name] = dict(bytes=size, sha256=digest.hexdigest())
                if pipe.read(1) or proc.wait():
                    raise ValueError('Invalid saved XML tree')
    return files


def _key(value):
    return sha256(value.encode()).hexdigest()


class Exports:
    """One replaceable checkpoint per component. Never advance storage/* here."""

    def __init__(self, git, config, expected):
        self.git = git
        self.config = config
        self.expected = expected
        self.prefix = 'refs/crs-sync/' + _key(config['environment']) + '/'
        refs = git.execute('for-each-ref', '--format=%(refname) %(objectname)', self.prefix).stdout
        self.refs = {}
        for line in refs.decode().splitlines():
            ref, oid = line.split()
            if re.fullmatch(self.prefix + '[0-9a-f]{64}', ref):
                self.refs[ref] = oid

    def _binding(self, row):
        source = self.config['document']['repositories'][row['profile']]
        binding = {k: row[k] for k in ('kind', 'path', 'profile', 'repository_id', 'repository_version', 'number')}
        return dict(binding, endpoint=snapshot.snapshot_endpoint(source['url']), platform=source['platform'])

    def _context(self, row):
        pin = self.config.get('required_baseline') if row['kind'] == 'cf' else None
        return dict(schema=1, environment=self.config['environment'], commit=self.expected,
                    baseline_id=pin['baseline_id'] if pin else None)

    def _matches(self, row, meta):
        binding = self._binding(row)
        if (set(meta) != binding.keys() | {'root_id', 'coverage', 'files', 'index_sha256'}
                or any(meta[k] != v for k, v in binding.items())
                or meta['coverage'] not in ('complete', 'partial')
                or (row['kind'] == 'cfe' and meta['coverage'] != 'complete')):
            return False
        pin = self.config.get('required_baseline') if row['kind'] == 'cf' else None
        return not pin or meta['root_id'] == pin['root_id']

    def save(self, row, source, proof, old, stage):
        meta, _, files = source
        if not self._matches(row, meta):
            raise ValueError('Export differs from preview')
        if len(files) != meta['files'] or snapshot.index_hash(files) != meta['index_sha256']:
            raise ValueError('Export differs from its file inventory')
        tree = snapshot.stage_component(self.git, source, old, stage)
        saved = dict(self._context(row), component=meta, verification=_verification(proof), tree=tree)
        blob = snapshot._oid(self.git, 'hash-object', '-w', '--stdin', input=snapshot._encoded(saved))
        oid = snapshot._tree(self.git, {'metadata': ('100644', 'blob', blob), 'xml': ('040000', 'tree', tree)})
        ref = self.prefix + _key(row['path'])
        self.git.execute('update-ref', '--no-deref', ref, oid, self.refs.get(ref, '0' * 40))
        self.refs[ref] = oid
        return meta, snapshot.StagedTree(tree), files

    def restore(self, row):
        oid = self.refs.get(self.prefix + _key(row['path']))
        if not oid:
            return None
        try:
            saved = json.loads(self.git.execute('cat-file', 'blob', oid + ':metadata').stdout)
            if any(saved[k] != v for k, v in self._context(row).items()):
                return None
            meta = saved['component']
            if not self._matches(row, meta):
                return None
            tree = snapshot._oid(self.git, 'rev-parse', '--verify', oid + ':xml')
            if tree != saved['tree']:
                return None
            files = _inventory(self.git, tree)
            if len(files) != meta['files'] or snapshot.index_hash(files) != meta['index_sha256']:
                return None
            raw = self.git.execute('cat-file', 'blob', tree + ':Configuration.xml').stdout
            snapshot.check_root(raw, files, meta['root_id'])
            return (meta, snapshot.StagedTree(tree), files), _verification(saved['verification'])
        except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError):
            return None

    def finish(self):
        # A concurrent retry may have replaced a checkpoint. Only delete the IDs we saw.
        for ref, oid in self.refs.items():
            self.git.execute('update-ref', '--no-deref', '-d', ref, oid, allowed=(0, 1, 128))
