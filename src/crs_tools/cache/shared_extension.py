"""Store the verified wire records of one CFE per environment and component."""
import hashlib
from contextlib import contextmanager
from pathlib import Path
import tempfile
from uuid import uuid4

from crs_tools.cache import shared_native as shared
from crs_tools.cache import extension_dependencies
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage, publish_new
from crs_tools.runtime import resource_limits as limits
from crs_tools.repository.external_data import VersionIndex


def settings(environment, profile, config):
    """An explicit component directory wins, otherwise inherit the primary store."""
    primary = environment['components']['src/cf']
    directory = environment.get('document', {}).get('repositories', {}).get(primary, {}).get('shared_native_directory')
    if directory and not config.get('shared_native_directory'):
        config['shared_native_directory'] = environment['config_path'].parent / directory
    config['extension_scope'] = (environment['environment'], profile)
    return config


class ExtensionCache:
    def __init__(self, config, binding):
        self.path = Path(config['shared_native_directory']).absolute() / shared.DATABASE
        self.binding = {k:binding[k] for k in ('repository_id','repository_version','platform')}
        scope = (*config.get('extension_scope', ()), config['url'], binding['repository_id'], binding['platform'])
        self.env = 'cfe:' + hashlib.sha256('\0'.join(scope).encode()).hexdigest()
        self.previous = None
        self.needs_index = False
        self.prior = None
        self.restored = False

    def missing(self):
        """Only an absent scope may be initialized from the remote head."""
        if not self.path.is_symlink() and not self.path.exists():
            return True
        with shared.database(self.path) as db:
            if shared._head(db, self.env) is not None:
                return False
            if db.execute('SELECT 1 FROM records WHERE env=? LIMIT 1', (self.env,)).fetchone():
                raise ValueError('Orphaned native CFE records')
            return True

    @contextmanager
    def historical(self, series, root, revision):
        """Open a private delta over a pinned, read-only extension generation."""
        if not self.path.is_file():
            raise ValueError('Missing native CFE baseline for historical delta')
        step = series.get('step')
        path = step['path'] if step else series['work'] / (uuid4().hex + '.sqlite3')
        if step and (step['env'] != self.env or step['revision'] != revision
                     or limits.file_digest(path) != step['digest']):
            raise ValueError('Intermediate extension snapshot changed')
        with shared.database(self.path) as source, shared.database(path, write=True) as db:
            if step:
                state = step['state']
                if shared._head(source, self.env) != state['generation']:
                    raise ValueError('Active CFE changed during historical projection')
            else:
                state, _ = shared._inventory(source, self.env)
            if (state['root_id'] != root or
                    any(state[k] != self.binding[k] for k in ('repository_id','platform'))):
                raise ValueError('Cached CFE belongs to another configuration root or repository')
            records = HistoricalRecords(source, self.env, state, db, path, step)
            source.commit()  # Subsequent selected reads still check the pinned hashes.
            yield state, records
        series['step'] = dict(path=path, digest=limits.file_digest(path), state=state,
                              env=self.env, revision=self.binding['repository_version'],
                              extra=records.extra, manifest=records.manifest, headers=records.headers)

    def restore(self, output, *, root=None, previous_output=None):
        """Restore the requested version, or explicitly stage a verified delta base."""
        self.previous = self.prior = None
        self.restored = False
        self.needs_index = False
        if not self.path.is_file():
            return False
        with shared.database(self.path) as db:
            self.previous = shared._head(db, self.env)
            if not self.previous:
                return False
            state, _ = shared._inventory(db, self.env)
            self.prior = state
            if any(state[k] != self.binding[k] for k in ('repository_id','platform')):
                raise ValueError('Cached CFE belongs to another repository or platform')
            hit = state['repository_version'] == self.binding['repository_version']
            if not hit:
                if previous_output is None:
                    return False
                output = previous_output
            if root is not None and state['root_id'] != root:
                raise ValueError('Cached CFE belongs to another configuration root')
            info = state['objects']
            self.needs_index = ('dependencies' not in info or
                (info['dependencies'] is not None and info['dependencies']['format'] != extension_dependencies.FORMAT))
            size = info['size']
            HistoricalRecords.check_size(size)
            limits.OutputSpace(output.parent, purpose='CFE archive').consume(size)
            with tempfile.TemporaryDirectory(dir=output.parent) as folder:
                staged = Path(folder)/'archive.bin'
                with staged.open('xb') as f:
                    for chunk in _archive_parts(db, self.env, state):
                        f.write(chunk)
                if staged.stat().st_size != size or limits.file_digest(staged) != info['sha256']:
                    raise ValueError('Cached CFE archive checksum mismatch')
                publish_new(staged, output)
        self.restored = True
        return hit

    def publish(self, verified, *, number=None):
        """Keep exact archive framing and share payloads, including duplicate stream bytes."""
        storage = verified.index.payloads
        if not hasattr(storage, 'layout'):
            storage = FileStorage(verified.path, retain_layout=True)
        header, order, tail = storage.layout
        info = dict(header=header.hex(), order=order, tail=tail.hex(), sha256=verified.sha256,
                    size=storage.fingerprint[0])
        previous = self.prior['packed_entries'] if self.prior else {}
        entries = {}
        # The wire index addresses payloads by SHA-1. Bodies and streams are
        # compressed, metadata headers and the manifest are already decoded.
        compressed = set()
        for oid, _, body, streams in verified.index.select(None):
            compressed.add(body)
            for name, key in streams.items():
                if key != verified.records[name]['stream_version']:
                    raise ValueError('CFE stream version differs from packed bytes: '+name)
                compressed.add(key)

        def rows():
            for key in storage:
                raw = storage[key]
                # A version probe without an output for the old archive only
                # checked the inventory. In that case _put must recheck the blobs.
                if self.restored and key in previous:
                    if hashlib.sha256(raw).hexdigest() != previous[key]['sha256']:
                        raise ValueError('CFE payload differs for the same wire key')
                    # Previously uncompressed metadata must be checked as DEFLATE
                    # if a new manifest first references it as a body or stream.
                    decoded = self.prior['entries'][key]
                    if key not in compressed or decoded != previous[key]['sha256']:
                        entries[key] = decoded
                        continue
                entries[key] = (native.inflated_fingerprint(raw)[1] if key in compressed
                                else hashlib.sha256(raw).hexdigest())
                yield from shared._changes({}, {key:raw})

        def check():
            if limits.file_digest(verified.path) != verified.sha256:
                raise ValueError('CFE archive changed before publication')

        def index(db, prior):
            return extension_dependencies.update(db, self.env, prior, verified, storage, entries)

        state = dict(self.binding, root_id=verified.root_id, objects=info)
        if number is not None:
            state['repository_number'] = number
        result = shared._write(self.path, self.env, state,
                               entries, rows(), previous=self.previous, removed=previous.keys()-storage.keys(), verify=check,
                               index=index)
        return dict(result, dependencies=info.get('dependencies'))

    @contextmanager
    def indexed_records(self, root, archive_sha256, *, number=None):
        """Bind all selected reads to one checked SQLite generation."""
        if not self.path.is_file():
            yield None
            return
        with shared.database(self.path) as db:
            if not shared._head(db, self.env):
                yield None
                return
            state, _ = shared._inventory(db, self.env)
            if (any(state[k] != v for k,v in self.binding.items()) or state['root_id'] != root
                    or state['objects']['sha256'] != archive_sha256):
                if number is not None:
                    raise ValueError('CFE cache changed before XML projection')
                yield None
                return
            if number is not None and state.get('repository_number') != number:
                raise ValueError('CFE revision differs from XML preview')
            rows = extension_dependencies.read(db, self.env, state)

            def read(name):
                wire, digest = rows[name][:2]
                payload = _payload(db, self.env, state, wire)
                value = native.inflate(payload)
                if digest != state['entries'][wire] or hashlib.sha256(value).hexdigest() != digest:
                    raise ValueError('Invalid indexed CFE content')
                return value

            yield (rows, read) if rows else None

    def reference_records(self, root, archive_sha256, keys):
        """Return verified original members of a conservative scope, or decline a cache miss."""
        with self.indexed_records(root, archive_sha256) as indexed:
            if not indexed:
                return None
            rows, read = indexed
            selected = rows and extension_dependencies.select(rows, root, set(keys))
            if not selected or len(selected) >= len(rows):
                return None
            return {name:read(name) for name in selected}


def _payload(db, env, state, key):
    raw = shared.SharedCache._selected(db, env, state, (key,)).get(key)
    if raw is None or hashlib.sha1(raw).hexdigest() != key:
        raise ValueError('Invalid cached CFE payload')
    return raw


def _archive_parts(db, env, state):
    info = state['objects']
    header = bytes.fromhex(info['header'])
    yield header
    size = len(header)
    for key in info['order']:
        raw = _payload(db, env, state, key)
        size += len(raw) + 8
        if size > info['size']:
            raise ValueError('Oversized cached CFE records')
        yield native.record(raw)
    yield bytes.fromhex(info['tail'])


class HistoricalRecords:
    """VersionIndex payloads backed by shared records and private SQLite additions."""
    def __init__(self, source, env, state, db, path, step):
        self.source, self.env, self.state, self.db = source, env, state, db
        self.space = limits.OutputSpace(path.parent, purpose='CFE history')
        self.extra = dict(step['extra']) if step else {}
        self.headers = dict(step['headers']) if step else {}
        if step:
            self.manifest = step['manifest']
        else:
            info = state['objects']
            self.check_size(info['size'])
            digest = hashlib.sha256()
            size = 0
            for part in _archive_parts(source, env, state):
                digest.update(part)
                size += len(part)
            if size != info['size'] or digest.hexdigest() != info['sha256']:
                raise ValueError('Cached CFE archive checksum mismatch')
            self.manifest = bytes.fromhex(info['tail'])[-56:-36].hex()

    @staticmethod
    def check_size(size):
        budget = limits.get('storage_bytes', file_backed=True)
        if budget is not None and size > budget:
            raise ValueError('Oversized cached CFE archive')

    def __contains__(self, key):
        return key in self.extra or key in self.state['packed_entries']

    def __getitem__(self, key):
        if key in self.extra:
            return b''.join(shared._parts(self.db, *self.extra[key]))
        return _payload(self.source, self.env, self.state, key)

    def put(self, key, raw, *, compressed=False):
        if len(raw) > limits.get('record_bytes') or hashlib.sha1(raw).hexdigest() != key:
            raise ValueError('Invalid historical CFE record')
        if compressed:
            native.inflated_fingerprint(raw)
        digest = hashlib.sha256(raw).digest()
        if key in self:
            if hashlib.sha256(self[key]).digest() != digest:
                raise ValueError('Different historical payload for the same wire key')
            return
        info = dict(sha256=digest.hex(), bytes=len(raw))
        self.extra[key] = shared._put(self.db, self.space, info, (raw,)), digest, len(raw)

    def index(self):
        manifest = native.Parser(self[self.manifest].decode('utf-8-sig')).documents()[0]
        return VersionIndex(self, manifest=manifest)

    def advance(self, manifest):
        raw = native.text_bytes([manifest])
        self.manifest = hashlib.sha1(raw).hexdigest()
        self.put(self.manifest, raw)
        index = VersionIndex(self, manifest=manifest)
        keys = {self.manifest}
        for _, meta, body, streams in index.select(None):
            keys.update((meta, body, *streams.values()))
        sizes = self.state['packed_entries']
        size = sum(self.extra[k][2] if k in self.extra else sizes[k]['bytes'] for k in keys)
        self.check_size(size + 36 * len(keys) + 136)
        self.current = index
