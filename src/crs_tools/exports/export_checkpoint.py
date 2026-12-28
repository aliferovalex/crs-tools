"""Keep a converter result private until the corresponding Git tree is durable."""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
from tempfile import mkdtemp

from crs_tools.changes.preparation_journal import atomic, file_lock
from crs_tools.exports.export_seal import Seal, digest, private
from crs_tools.runtime import resource_limits as limits


_current = ContextVar('cf_export_attempt', default=None)


@lru_cache(maxsize=16)
def _tool(path, stamp):
    return path, limits.file_digest(path)


def _identity(exe):
    path = Path(exe).resolve()
    stamp = path.stat()
    return _tool(path, (stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns))


def _scan(xml):
    from crs_tools.exports import partial_baseline
    private(xml, directory=True)
    for name in ('.git', '.gitignore', '.crs-cache', partial_baseline.MARKER):
        if os.path.lexists(xml/name):
            raise ValueError('Reserved path in converter output')

    def check(name, path, checksum):
        private(path)

    return partial_baseline.scan(xml, verified_file=check)


def pending_partial(cache):
    root = Path(cache)/'ip'
    if not os.path.lexists(root):
        return False
    private(root, directory=True)
    for folder in root.iterdir():
        if folder.name != 'use.lock':
            private(folder, directory=True)
            if os.path.lexists(folder/'seal.json'):
                return True
    return False


def _discard_unsealed(point, owner):
    if (os.path.lexists(point.root) and os.path.samestat(owner, private(point.root, directory=True))
            and not os.path.lexists(point.marker)):
        shutil.rmtree(point.root)


class Result(Seal):
    members = Seal.members | {'report.json'}

    def __init__(self, root, identity):
        super().__init__(root, identity)
        self.owner = private(root, directory=True)

    def _read(self):
        if not os.path.samestat(self.owner, private(self.root, directory=True)):
            raise ValueError('Converter checkpoint directory changed')
        private(self.root/'report.json')
        return super()._read()

    def save(self, report, source):
        index = _scan(self.xml)
        path = self.root/'report.json'
        atomic(path, dict(report=report, source=str(source) if source else None, files=index))
        self.write(self.marker, fingerprint=digest(index), report=limits.file_digest(path),
                   size=path.stat().st_size, attempt=self.root.name)
        return index

    def read(self, source):
        self.seal = self._read()
        path = self.root/'report.json'
        if private(path).st_size != self.seal['size'] or self.seal['attempt'] != self.root.name:
            raise ValueError('Invalid converter checkpoint')
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != self.seal['report']:
            raise ValueError('Converter report changed')
        saved = json.loads(raw)
        index = _scan(self.xml)
        if index != saved['files'] or digest(index) != self.seal['fingerprint']:
            raise ValueError('Converter file inventory changed')
        report = saved['report']
        if source:
            # The input fragment was rematerialized at another path. Its exact
            # digest is part of the binding. Validate both original paths first.
            if (Path(report['input']).resolve() != Path(saved['source']).resolve()
                    or Path(report['output_dir']).resolve() != self.xml.resolve()):
                raise ValueError('Foreign CF export report')
            report = dict(report, input=str(source))
        return report, self.xml, index


class Attempt:
    def __init__(self, resources):
        self.resources = resources
        self.points = {}
        self.directory = None
        self.locked = False

    def bind(self, directory, state, context, *, initial=False):
        native = {k:state[k] for k in ('generation','repository_id','repository_version',
                                       'root_id','platform','cf_sha256')}
        self.directory = Path(directory).resolve()/('ip' if initial else 'xp')
        self.binding = digest([self.directory, native, context])

    def obtain(self, driver, inputs, convert, source):
        root = self.directory
        if not self.locked:
            root.mkdir(mode=0o700, exist_ok=True)
            private(root, directory=True)
            self.resources.enter_context(file_lock(root/'use.lock', ValueError('CF export in progress')))
            self.locked = True
        tool = _identity(driver.executable)
        identity = digest([1, self.binding, tool, driver.timeout_seconds, inputs])
        prefix = identity[:16] + '-'
        for directory in sorted(root.glob(prefix+'*')):
            private(directory, directory=True)
            if not os.path.lexists(directory/'seal.json'):
                continue
            point = Result(directory, identity)
            result = point.read(source)
            self.points[point.xml] = point
            return result
        # The stable path is part of CF reports. Publish the seal, never rename
        # the converter output between conversion and validation.
        point = Result(Path(mkdtemp(dir=root, prefix=prefix)), identity)
        self.resources.callback(_discard_unsealed, point, point.owner)
        try:
            report = convert(point.xml)
        except ValueError as error:
            error.checkpoint_output = point.xml
            raise
        if not isinstance(report, dict) or report.get('ok', True) is not True:
            # Platform coverage and tolerated failed reports need live evidence.
            return report, point.xml, None
        if _identity(driver.executable) != tool:
            raise ValueError('Converter changed during export')
        if 'output_dir' in report and Path(report['output_dir']).resolve() != point.xml.resolve():
            raise ValueError('Foreign converter output')
        if source and (Path(report.get('input','')).resolve() != source.resolve()
                       or Path(report.get('output_dir','')).resolve() != point.xml.resolve()):
            raise ValueError('Foreign CF export report')
        index = point.save(report, source)
        self.points[point.xml] = point
        return report, point.xml, index

    def restored_settings(self, xml, files, report, source):
        point = self.points.get(xml)
        if not point:
            return
        from crs_tools.exports.xml_inventory import identities
        files = identities(files)
        if point.seal['fingerprint'] != digest(files):
            if point.save(report, source) != files:
                raise ValueError('Restored settings differ from verified files')

    def finish(self):
        for point in self.points.values():
            point.finish()


@contextmanager
def attempt():
    with ExitStack() as resources:
        batch = Attempt(resources)
        token = _current.set(batch)
        try:
            yield batch
        finally:
            _current.reset(token)


def active():
    batch = _current.get()
    return batch if batch and batch.directory else None


def configuration(driver, source, target, state, selection, *, fragment=False):
    from crs_tools.exports import platform_fallback
    from crs_tools.compiler import platform_export

    def convert(output):
        return platform_fallback.configuration(driver, source, output, state, partial=True, fragment=fragment)

    batch = active()
    if not batch or not isinstance(getattr(driver, 'executable', None), (str, Path)):
        return convert(target), target, None
    inputs = ['cf', state['cf_sha256'], selection, fragment, platform_export.fallback_tool()]
    return batch.obtain(driver, inputs, convert, source)
