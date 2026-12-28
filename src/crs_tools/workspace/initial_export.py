"""One sealed, unpublished export for the first managed complete CF baseline."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from crs_tools.changes.preparation_journal import atomic
from crs_tools.exports import configuration_inventory as inventory
from crs_tools.workspace.timing import stage


class InitialExportError(ValueError):
    def __init__(self):
        super().__init__('Initial XML checkpoint does not match the verified snapshot')


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def pending(root):
    return os.path.lexists(Path(root)/'initial-xml')


def version_set(config, plan, probe):
    """Keep only version identities and a hash of the component settings across restarts."""
    cache = Path(config['initial_cache'])
    marker = plan_path(config)
    keys = ('repository_id', 'repository_version', 'number')
    rows = plan['components']
    components = []
    for row in rows:
        settings = config['document']['repositories'][row['profile']]
        components.append([row['path'], row['profile'], settings['url'], settings['platform']])
    context = digest([plan['environment'], plan['branch'], str(cache), components])
    versions = [{key: row[key] for key in keys} for row in rows]
    if pending(cache) or ((cache/'baseline.json').is_file() and os.path.lexists(marker)):
        try:
            if _private(marker).st_size > 1024*1024:
                raise InitialExportError()
            saved = json.loads(marker.read_bytes())
            before = saved['versions']
            if (saved['binding'] != digest([context, before]) or len(before) != len(rows)):
                raise InitialExportError()
            for row, original in zip(rows, before):
                if (original.keys() != set(keys) or row['repository_id'] != original['repository_id']
                        or row['number'] < original['number']):
                    raise InitialExportError()
                old = dict(row, **original)
                if row['number'] == old['number']:
                    if row['repository_version'] != old['repository_version']:
                        raise InitialExportError()
                else:
                    check = probe(row['profile'], dict(old, verify_ancestor=True))
                    if not successor(old, check):
                        raise InitialExportError()
                row.update(original)
        except (KeyError, AttributeError, TypeError, OSError, json.JSONDecodeError) as exc:
            raise InitialExportError() from exc
    else:
        if os.path.lexists(marker):
            if _private(marker).st_size > 1024*1024:
                raise InitialExportError()
            try:
                prior = json.loads(marker.read_bytes())
                if prior['binding'] != digest([context, prior['versions']]):
                    raise InitialExportError()
            except (TypeError, KeyError, ValueError) as exc:
                raise InitialExportError() from exc
        atomic(marker, dict(binding=digest([context, versions]), versions=versions))
    return marker


def plan_path(settings):
    return Path(settings['git_directory'])/('crs-initial-' + digest(settings['environment']) + '.json')


def successor(row, live):
    return (live['repository_id'] == row['repository_id'] and live['number'] > row['number']
            and live.get('verified_ancestor') == row['repository_version']
            and live['repository_version'] != row['repository_version'])


def _private(path, *, directory=False):
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if directory else
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise InitialExportError()
    return info


def _index(xml):
    _private(xml, directory=True)
    for name in ('.git', '.gitignore', '.crs-cache'):
        if os.path.lexists(xml/name):
            raise InitialExportError()
    return inventory.index_files(xml, file_backed=True)


class Checkpoint:
    def __init__(self, cache, state, request, require_dump):
        self.root = cache.directory/'initial-xml'
        self.xml = self.root/'xml'
        self.marker = self.root/'seal.json'
        generation = state['generation']
        binding = {key: state[key] for key in ('repository_id', 'root_id', 'repository_version',
                                                'platform', 'generation', 'cf_sha256')}
        settings = {key: request.get(key) for key in ('git_export', 'cf_exporter', 'executable',
                                                       'shared_native_directory', 'workspace_layout')}
        marker = plan_path(request['git_export'])
        if os.path.lexists(marker):
            if _private(marker).st_size > 1024*1024:
                raise InitialExportError()
            settings['plan'] = sha256(marker.read_bytes()).hexdigest()
        self.identity = digest([binding, cache.index_checksum(generation), settings, require_dump])
        self.seal = None

    def _read(self):
        _private(self.root, directory=True)
        if ({p.name for p in self.root.iterdir()} != {'xml', 'seal.json'}
                or _private(self.marker).st_size > 2048):
            raise InitialExportError()
        data = json.loads(self.marker.read_bytes())
        if (not isinstance(data, dict) or data.get('schema') != 1
                or data.get('binding') != self.identity or type(data.get('require_dump')) is not bool
                or data.get('checksum') != digest({k:v for k,v in data.items() if k != 'checksum'})):
            raise InitialExportError()
        return data

    def obtain(self, export):
        if export is None and not pending(self.root.parent):
            raise InitialExportError()
        if pending(self.root.parent):
            with stage('xml.resume'):
                try:
                    self.seal = self._read()
                    files = _index(self.xml)
                    if inventory.fingerprint(files) != self.seal['fingerprint']:
                        raise InitialExportError()
                    return files, self.seal['require_dump']
                except (KeyError, ValueError, OSError) as exc:
                    raise InitialExportError() from exc
        with TemporaryDirectory(dir=self.root.parent, prefix='ix-') as tmp:
            path = Path(tmp)/'out'
            path.mkdir()
            with stage('xml.export'):
                required = export(path/'xml')
            with stage('xml.seal'):
                files = _index(path/'xml')
                self.seal = dict(schema=1, binding=self.identity, require_dump=required,
                                 fingerprint=inventory.fingerprint(files))
                self.seal['checksum'] = digest(self.seal)
                atomic(path/'seal.json', self.seal)
                path.rename(self.root)
                files.base = self.xml.resolve()
                return files, required

    def restored_settings(self, files):
        self.seal.pop('checksum')
        self.seal['fingerprint'] = inventory.fingerprint(files)
        self.seal['checksum'] = digest(self.seal)
        atomic(self.marker, self.seal)

    def finish(self):
        if self._read() != self.seal:
            raise InitialExportError()
        _private(self.xml, directory=True)
        # Detach the owned checkpoint before reclaiming it. A cleanup interruption
        # cannot leave a half-deleted seal masquerading as a resumable export.
        with TemporaryDirectory(dir=self.root.parent, prefix='ix-') as tmp:
            self.root.rename(Path(tmp)/'done')
