"""One sealed, unpublished export for the first managed complete CF baseline."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.changes.preparation_journal import atomic
from crs_tools.exports import configuration_inventory as inventory
from crs_tools.exports.export_seal import InitialExportError, Seal, digest, private as _private
from crs_tools.workspace.timing import stage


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
    from crs_tools.exports.export_checkpoint import pending_partial
    if pending(cache) or pending_partial(cache) or ((cache/'baseline.json').is_file() and os.path.lexists(marker)):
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


def _index(xml):
    _private(xml, directory=True)
    for name in ('.git', '.gitignore', '.crs-cache'):
        if os.path.lexists(xml/name):
            raise InitialExportError()
    return inventory.index_files(xml, file_backed=True)


class Checkpoint(Seal):
    def __init__(self, cache, state, request, require_dump):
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
        super().__init__(cache.directory/'initial-xml', digest([binding, cache.index_checksum(generation), settings, require_dump]))

    def _read(self):
        data = super()._read()
        if type(data.get('require_dump')) is not bool:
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
                self.write(path/'seal.json', require_dump=required, fingerprint=inventory.fingerprint(files))
                path.rename(self.root)
                files.base = self.xml.resolve()
                return files, required

    def restored_settings(self, files):
        self.write(self.marker, require_dump=self.seal['require_dump'], fingerprint=inventory.fingerprint(files))
