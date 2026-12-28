"""Pin verified exports in the local bare Git repository until publication."""
from hashlib import sha256
import json
import re
from uuid import uuid4
from xml.etree import ElementTree as ET

from crs_tools.workspace.git_baseline import Tree
from crs_tools.workspace import environment_snapshot as snapshot, native_checkpoint


def _verification(proof):
    """Keep only the exporter's public counters and mode, never its settings."""
    counters = ('changed_files', 'delta_metadata_bytes', 'records', 'recompressed', 'exported_files',
                'removed_files', 'designer_forms', 'ibcmd_forms', 'direct_files')
    result = {k: proof[k] for k in counters if type(proof.get(k)) is int}
    if proof.get('mode') in ('module_delta', 'xml_delta', 'sqlite_xml_delta', 'sqlite_xml_forms', 'full_fallback',
                             'cf_rename', 'cf_structure'):
        result['mode'] = proof['mode']
    if result.get('mode') == 'full_fallback' and proof.get('fallback_stage') in ('inventory','designer','ibcmd','verification'):
        result['fallback_stage'] = proof['fallback_stage']
    digest = proof.get('membership_sha256')
    if isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest):
        result['membership_sha256'] = digest
    return result


def _key(value):
    return sha256(value.encode()).hexdigest()


class Exports:
    """One checkpoint per current component and per intermediate version. Never advance storage/* here."""

    def __init__(self, git, config, expected):
        self.git = git
        self.config = config
        self.expected = expected
        self.prefix = 'refs/crs-sync/' + _key(config['environment']) + '/'
        refs = git.execute('for-each-ref', '--format=%(refname) %(objectname)', self.prefix).stdout
        self.identity = uuid4().hex
        self.claims = {}
        self.refs = {}
        self.attempts = {}
        for line in refs.decode().splitlines():
            ref, oid = line.split()
            if re.fullmatch(self.prefix + '[0-9a-f]{64}(?:-[0-9a-f]{32})?', ref):
                self._remember(ref, oid)

    def _remember(self, ref, oid):
        if ref not in self.refs:
            key = ref[:len(self.prefix) + 64]
            self.attempts.setdefault(key, []).append(ref)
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

    def _ref(self, row):
        key = row['path']
        if row.get('historical'):
            key += ':' + row['repository_version']
        return self.prefix + _key(key)

    def save(self, row, source, proof, old, stage):
        meta, _, files = source
        if not self._matches(row, meta):
            raise ValueError('Export differs from preview')
        series = row.get('series', {})
        stream = series.get('git_history')
        streaming = stream is not None and stream.pending is not None
        blocks = series.get('index_blocks') if streaming else None
        if type(files) is snapshot.HistoryInventory:
            blocks = series.get('index_blocks')
            if (not blocks or not isinstance(source[1], snapshot.StagedTree)
                    or not blocks.confirmed(files, source[1].oid, meta)):
                raise ValueError('Export differs from its file inventory')
        if not snapshot.matches_inventory(files, meta, blocks=blocks):
            raise ValueError('Export differs from its file inventory')
        tree = snapshot.stage_component(self.git, source, old, stage)
        saved = dict(self._context(row), component=meta, verification=_verification(proof), tree=tree)
        ref = self._ref(row)
        if streaming:
            if not row.get('historical') or row['kind'] != 'cf' or meta['coverage'] not in ('partial', 'complete'):
                raise ValueError('Unexpected component in Git history stream')
            native_checkpoint.save(row, saved, ref + '-' + stream.identity)
            ref, oid = stream.checkpoint(ref, saved)
        else:
            blob = snapshot._oid(self.git, 'hash-object', '-w', '--stdin', input=snapshot._encoded(saved))
            oid = snapshot._tree(self.git, {'metadata': ('100644', 'blob', blob), 'xml': ('040000', 'tree', tree)})
            ref += '-' + self.identity
            self.git.execute('update-ref', '--no-deref', ref, oid, '0' * 40)
        self._claim(ref, oid, saved)
        self._remember(ref, oid)
        return meta, snapshot.StagedTree(tree), files

    def _claim(self, ref, oid, saved):
        # Unscoped legacy refs remain readable but have no attempt identity.
        if ref and re.fullmatch(self.prefix + '[0-9a-f]{64}-[0-9a-f]{32}', ref):
            claim = dict(oid=oid)
            if 'native' in saved:
                claim['native'] = saved['native']
            self.claims[ref] = claim

    def restore(self, row):
        for ref in self.attempts.get(self._ref(row), ()):
            result = self._restore(row, self.refs[ref], ref)
            if result is not None:
                series = row.get('series', {})
                series.pop('index_blocks', None)
                series.pop('cf_inventory', None)
                series.pop('prior_dump', None)
                return result
        return None

    def _restore(self, row, oid, ref=None):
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
            source = Tree(self.git, tree)
            series = row.get('series', {})
            history = (row.get('historical') and row['kind'] == 'cf' and 'git_history' in series)
            prior = series.get('restored_inventory') if history else None
            if prior and prior[0] == row['preceding']['tree']:
                files = source.inventory_after(*prior)
            else:
                files = source.inventory()
            if not snapshot.matches_inventory(files, meta):
                return None
            raw = source.blob('Configuration.xml')
            snapshot.check_root(raw, files, meta['root_id'])
            proof = _verification(saved['verification'])
            if history:
                native_checkpoint.remember(row, saved, ref)
                series['restored_inventory'] = tree, files
            if 'native' not in saved or history and 'native_point' in series:
                self._claim(ref, oid, saved)
            return (meta, snapshot.StagedTree(tree), files), proof
        except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError):
            return None
