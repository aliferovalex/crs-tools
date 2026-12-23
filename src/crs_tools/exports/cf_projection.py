"""Project selected CF records and their original versions for a scoped export."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.compiler.compiler_report import CompilationRejected, storage_inventory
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
        report = stock_context(compiler, projection, output, platform, rows.keys() - dropped, replacements)
        yield projection, output, report['export']['storage']['entries']


def stock_context(compiler, source, output, platform, members, selected):
    """Export a donor without recursively invoking its own recovery."""
    try:
        return compiler._stock_export(source, output, platform, allow_partial=True, indexed=False)
    except CompilationRejected as error:
        return _context_report(error, source, output, members, selected)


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


def selected_export(compiler, source, target, platform, root_record, members, selected, *, allow_partial=False, indexed=False):
    """Use a checked partial report only when Configuration is context, never a target."""
    options = {}
    if allow_partial:
        options['allow_partial'] = True
    if indexed:
        options['indexed'] = True
    try:
        return compiler.export_configuration(source, target, platform, **options), False
    except CompilationRejected as error:
        report = _context_report(error, source, target, members, selected, root_record, recover_indexes=not indexed)
    report = compiler.supplement_export(source, target, platform, report, indexed=False, allow_partial=True,
                                        recover_configuration_assets=False, require_whole_forms=not allow_partial)
    rows, _ = storage_inventory(report, source, target, members, missing_root=True)
    if indexed:
        from crs_tools.exports.module_asset_export import index_selected_forms

        index_selected_forms(target, source, platform, rows, selected, report['export']['files_written'])
    return report, True


def _context_report(error, source, target, members, selected, root_record=None, *, recover_indexes=False):
    combined = recover_indexes and error.codes == {'missing_root_descriptor', 'entry_export_failed'}
    if not selected or (not combined and error.codes != {'missing_root_descriptor'}):
        raise error
    if root_record is None:
        root_record = cf_records.read_records(source, {'root'})['root']
    root = str(cf_records.root_identity(root_record))
    if any(key.partition('.')[0] == root for key in selected):
        raise error
    rows, _ = storage_inventory(error.report, source, target, members, missing_root=True,
                                recover_entries=combined)
    if not set(selected) <= rows.keys():
        raise ValueError('Scoped CF export is missing selected records')
    if root not in rows or rows[root]['disposition'] != 'opaque' or rows[root]['outputs']:
        raise ValueError('Scoped CF export did not prove an opaque root')
    if combined:
        from crs_tools.exports import projected_index_export

        failed = {key for key, row in rows.items() if row['disposition']=='failed'}
        if not failed <= set(selected):
            raise error
        projected_index_export.supplement(source, target, error.report, failed_only=True)
        if any(rows[key]['disposition']!='supported' for key in failed):
            raise error
    return error.report
