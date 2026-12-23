"""Checks shared by local compiler fixtures."""
from hashlib import sha256

from crs_tools.exports.module_asset_export import INDEX


def assert_index_entry(case, directory, source, key, path):
    rows = (directory / INDEX).read_text(encoding='utf-8').splitlines()
    case.assertEqual([row for row in rows if row.startswith('base\t')],
                     ['base\t' + sha256(source.read_bytes()).hexdigest()])
    entry, = [row.split('\t') for row in rows if row.endswith('\t' + path)]
    digest, owner, stamp, relative = entry
    case.assertEqual((digest, owner, relative), (sha256((directory / path).read_bytes()).hexdigest(), key, path))
    case.assertRegex(stamp, r'^\d+\.\d+$')


def external_form_paths(files):
    """Map full declarations to the former paths without the external source."""
    return {path: '/'.join(path.split('/')[-4:]) for path in files
            if path.startswith('ExternalDataSources/') and path.endswith('.xml')
            and path.split('/')[-2] == 'Forms'}


def omit_exported_record(directory, report, row, disposition, message):
    """Model a failed decoder in a disposable export without changing its source."""
    storage = report['export']['storage']
    if row['disposition'] != 'supported':
        raise AssertionError('Expected an exported record')
    for path in row['outputs']:
        (directory / path).unlink()
        report['export']['files_written'] -= 1
    row.update(disposition=disposition, outputs=[], message=message)
    storage['supported'] -= 1
    storage[disposition] += 1


def shorten_external_forms(directory, report):
    """Replay the old exporter layout, keeping the real native inventory."""
    rows = report['export']['storage']['entries']
    names = {path for row in rows for path in row['outputs']}
    paths = external_form_paths(names)
    if not paths or len(set(paths.values())) != len(paths):
        raise AssertionError('Expected distinct registered external forms')
    for row in rows:
        for index, name in enumerate(row['outputs']):
            aliases = [alias[:-4] + name[len(path)-4:] for path, alias in paths.items()
                       if name == path or name.startswith(path[:-4] + '/')]
            if not aliases:
                continue
            short, = aliases
            destination = directory / short
            if destination.exists():
                raise AssertionError('Short path already occupied: ' + short)
            destination.parent.mkdir(exist_ok=True, parents=True)
            (directory / name).rename(destination)
            row['outputs'][index] = short
    return next(row['logical_key'] for row in rows if any(p in paths.values() for p in row['outputs']))
