"""Store the verified wire records of one CFE per environment and component."""
import hashlib
from pathlib import Path
import tempfile

from crs_tools.cache import shared_native as shared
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
        self.removed = ()

    def restore(self, output, *, root=None):
        """A missing or different version is a miss. Damage to a matching version is fatal."""
        if not self.path.is_file():
            return False
        with shared.database(self.path) as db:
            self.previous = shared._head(db, self.env)
            if not self.previous:
                return False
            state, _ = shared._inventory(db, self.env)
            self.removed = state['entries'].keys()
            if any(state[k] != v for k,v in self.binding.items()):
                return False
            if root is not None and state['root_id'] != root:
                raise ValueError('Cached CFE belongs to another configuration root')
            info = state['objects']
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
        return True

    def publish(self, verified):
        """Keep exact archive framing and share payloads, including duplicate stream bytes."""
        storage = FileStorage(verified.path, retain_layout=True)
        header, order, tail = storage.layout
        info = dict(header=header.hex(), order=order, tail=tail.hex(), sha256=verified.sha256,
                    size=storage.fingerprint[0])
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
                entries[key] = (native.inflated_fingerprint(raw)[1] if key in compressed
                                else hashlib.sha256(raw).hexdigest())
                yield from shared._changes({}, {key:raw})

        def check():
            if limits.file_digest(verified.path) != verified.sha256:
                raise ValueError('CFE archive changed before publication')

        return shared._write(self.path, self.env, dict(self.binding, root_id=verified.root_id, objects=info),
                             entries, rows(), previous=self.previous, removed=self.removed, verify=check)
