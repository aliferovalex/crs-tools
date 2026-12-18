"""Project selected CF records and their original versions for a scoped export."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.formats import cf_records
from crs_tools.repository import cf_versions


@contextmanager
def recovery_export(compiler, source, platform, rows, versions, replacements):
    """Keep declarations for reference resolution, dropping only unselected streams."""
    dropped = {key for key in rows if '.' in key and key not in replacements}
    updates = dict(replacements)
    updates['versions'] = cf_versions.version_bytes(
        {key: value for key, value in versions.items() if key not in dropped})
    with TemporaryDirectory(prefix='native-export-recovery-', dir=compiler.work) as temporary:
        projection, output = Path(temporary)/'source.cf', Path(temporary)/'xml'
        cf_records.replace_records(source, projection, updates, dropped, file_backed=True)
        report = compiler._stock_export(projection, output, platform, allow_partial=True, indexed=False)
        yield projection, output, report['export']['storage']['entries']


def scoped_members(image, platform, *, root=None, versions=None):
    """Keep the original stamps and only registrations backed by the selected bodies."""
    members = dict(image)
    if root is not None:
        from crs_tools.metadata import native_collections
        members[root] = native_collections.project_root_members(image[root], root, platform, image)
    if versions is None:
        versions = cf_versions.versions(image['versions'])
    required = members.keys() | {'versions'}
    if not required <= versions.keys():
        raise ValueError('Scoped CF export lacks source version stamps')
    members['versions'] = cf_versions.version_bytes(
        {key: versions[key] for key in required | {''} if key in versions})
    return members
