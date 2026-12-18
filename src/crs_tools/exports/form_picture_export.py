"""Restore verified standard pictures in a complete export and update its index."""
from contextlib import ExitStack
from pathlib import Path

from crs_tools.compiler.form_standard_pictures import FORM_PATH, restore
from crs_tools.runtime import resource_limits as limits
from crs_tools.exports import export_files


def supplement(source, directory, report, *, indexed):
    from crs_tools.exports.calculation_form_export import replace_index
    from crs_tools.formats.cf_records import open_cf_records
    from crs_tools.exports.root_prefix_projection import source_stamp

    entries = report.get('export', {}).get('storage', {}).get('entries', ())
    layouts = [
        (name, row['logical_key'])
        for row in entries
        if row.get('disposition') == 'supported' and row.get('part_count') == 1
        and row['logical_key'].endswith('.0')
        for name in row.get('outputs', ()) if name.endswith(FORM_PATH)
    ]
    if not layouts:
        return
    directory = Path(directory).resolve()
    stamp = source_stamp(source)
    edits = {}
    with ExitStack() as stack:
        read = None

        def load(key):
            nonlocal read
            if read is None:
                read = stack.enter_context(open_cf_records(source, file_backed=True))
            return read(key)[1]

        for name, key in layouts:
            file = export_files.export_path(directory, name)
            if file.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Oversized managed form XML: ' + name)
            before = file.read_bytes()
            after = restore(before, lambda: load(key))
            if after != before:
                if name in edits:
                    raise ValueError('Conflicting managed form export path: ' + name)
                edits[name] = key, before, after
    if not edits:
        return
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory or source_stamp(source) != stamp):
        raise ValueError('Standard form pictures were exported from another CF or directory')
    aliases = {canonical.removesuffix('.xml') + FORM_PATH: prior.removesuffix('.xml') + FORM_PATH
               for canonical, prior in report.get('recovered_external_form_paths', {}).items()}
    index = replace_index(directory, source, {aliases.get(name, name): row for name, row in edits.items()}) if indexed else None
    for name, (_, _, after) in edits.items():
        export_files.export_path(directory, name).write_bytes(after)
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
