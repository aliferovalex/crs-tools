"""Private sealed export directories, shared by initial and incremental Git imports."""
from hashlib import sha256
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from crs_tools.changes.preparation_journal import atomic


class InitialExportError(ValueError):
    def __init__(self):
        super().__init__('Initial XML checkpoint does not match the verified snapshot')


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def private(path, *, directory=False):
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if directory else
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise InitialExportError()
    return info


class Seal:
    members = {'xml', 'seal.json'}

    def __init__(self, root, identity):
        self.root = root
        self.xml = root/'xml'
        self.marker = root/'seal.json'
        self.identity = identity
        self.seal = None

    def _read(self):
        private(self.root, directory=True)
        if ({p.name for p in self.root.iterdir()} != self.members
                or private(self.marker).st_size > 2048):
            raise InitialExportError()
        data = json.loads(self.marker.read_bytes())
        if (not isinstance(data, dict) or data.get('schema') != 1
                or data.get('binding') != self.identity
                or data.get('checksum') != digest({k:v for k,v in data.items() if k != 'checksum'})):
            raise InitialExportError()
        return data

    def write(self, marker, **fields):
        data = dict(schema=1, binding=self.identity, **fields)
        data['checksum'] = digest(data)
        atomic(marker, data)
        self.seal = data

    def finish(self):
        if self._read() != self.seal:
            raise InitialExportError()
        private(self.xml, directory=True)
        # Detach first. A cleanup interruption cannot leave a half-deleted seal.
        with TemporaryDirectory(dir=self.root.parent, prefix='ix-') as tmp:
            self.root.rename(Path(tmp)/'done')
