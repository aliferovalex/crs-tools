"""Store the verified wire records of one CFE per environment and component."""
import hashlib
from contextlib import contextmanager
from pathlib import Path
import tempfile

from crs_tools.cache import shared_native as shared
from crs_tools.cache import extension_dependencies
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage, publish_new
from crs_tools.runtime import resource_limits as limits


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
            budget = limits.get('storage_bytes', file_backed=True)
            if budget is not None and size > budget:
                raise ValueError('Oversized cached CFE archive')
            limits.OutputSpace(output.parent, purpose='CFE archive').consume(size)
            with tempfile.TemporaryDirectory(dir=output.parent) as folder:
                staged = Path(folder)/'archive.bin'
                with staged.open('xb') as f:
                    f.write(bytes.fromhex(info['header']))
                    for key in info['order']:
                        payload = shared.SharedCache._selected(db, self.env, state, (key,)).get(key)
                        if payload is None or hashlib.sha1(payload).hexdigest() != key:
                            raise ValueError('Invalid cached CFE payload')
                        f.write(native.record(payload))
                        if f.tell() > size:
                            raise ValueError('Oversized cached CFE records')
                    f.write(bytes.fromhex(info['tail']))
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
                payload = shared.SharedCache._selected(db, self.env, state, (wire,)).get(wire)
                if payload is None or hashlib.sha1(payload).hexdigest() != wire:
                    raise ValueError('Invalid indexed CFE payload')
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
