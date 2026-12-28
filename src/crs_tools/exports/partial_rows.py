"""Verify an existing XML selection from one local Config rows dump."""
from tempfile import TemporaryDirectory
from pathlib import Path
from xml.etree.ElementTree import ParseError

from crs_tools.changes import native_owner_paths, predefined_rebinding
from crs_tools.changes.partial_cf import fragment_image
from crs_tools.compiler import export_xml
from crs_tools.exports import export_coverage, export_checkpoint, partial_baseline
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_predefined_reader, native_streams
from crs_tools.repository.cf_versions import digest
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage.frozen_inputs import frozen_bytes, relative
from crs_tools.workspace.timing import history_call


def _coverage(table, roots, files, predefined, templates, retained_help=None):
    """Classify only diagnostics independently proven by the caller."""
    assets = table['source_assets']
    inventory = table['metadata_root_inventory']
    if (table['table'] != 'Config' or assets['schema_version'] != 2
            or assets['scope'] != 'scoped' or inventory['scope'] != 'scoped'
            or inventory['candidate_set_complete'] is not True or inventory['missing']
            or inventory['expected'] != len(roots) or inventory['emitted'] != len(roots)
            or len(inventory['entries']) != len(roots)
            or {r['uuid']: r['emitted_path'] for r in inventory['entries']
                if not r['reason'] and r['expected_path'] == r['emitted_path']} != roots
            or assets['opaque'] or assets['opaque_property_count']
            or table['module_text_rows'] != sum(p.endswith('.bsl') for p in files)
            or table['source_asset_rows'] != assets['emitted']
            or assets['emitted'] != len(files) - table['module_text_rows']):
        return False
    if assets['status'] == 'complete':
        return (assets['candidate_set_complete'] is True and not assets['missing']
                and assets['expected'] == assets['emitted'] and not assets['affected_assets']
                and not assets['reasons'])
    if (assets['status'] != 'unknown' or assets['candidate_set_complete'] is not False
            or len(assets['affected_assets']) != 1):
        return False
    row, = assets['affected_assets']
    code, key = row['code'], row['source_row_id']
    if (row['classification'] != 'source_asset_candidate_missing' or row['table'] != 'Config'
            or assets['reasons'] != {code: 1} or assets['expected'] != assets['emitted'] + assets['missing']):
        return False
    return ((code == 'source_asset.discovery.predefined_data_decoder_failed'
             and key in predefined and assets['missing'] == 0)
            or (code == 'source_asset.discovery.form_help_decoder_failed'
                and retained_help is not None and key == retained_help and assets['missing'] == 0)
            or (code == 'source_asset.discovery.metadata_decode_miss.family'
                and key in templates and assets['missing'] == 1))


def _convert(driver, folder, image, selected, platform):
    with TemporaryDirectory(dir=driver.work) as work:
        return _dump(driver, Path(work), folder / 'xml', image, selected, platform)


def _dump(driver, folder, target, image, selected, platform):
    rows = folder / 'rows'
    rows.mkdir()
    for name, raw in image.items():
        if '/' in relative(name):
            raise ValueError('Unsafe Config record name')
        (rows / (name + '__part0.bin')).write_bytes(native_metadata.compress(raw))
    # Keep the command line bounded for batches, independently of platform limits.
    names = folder / 'selection.txt'
    names.write_bytes(('\n'.join(sorted(selected)) + '\n').encode())
    history_call('rows_dir')
    report = driver.execute('mssql-dump-config', '--rows-dir', rows, '--output-dir', target,
                            '--file-name-list', names, '--extract-metadata-xml', '--extract-module-text',
                            '--no-binary-rows', '--platform', platform)
    return report, target


def verified_conversion(driver, folder, image, selected, platform, declarations, paths, before, previous, roots,
                        *, expected=None):
    batch = export_checkpoint.active()
    index = None
    if batch:
        inputs = ['rows', platform, sorted(selected), paths, sorted(roots),
                  {name:digest(raw) for name,raw in image.items()}]
        def convert(target):
            report, output = _convert(driver, target.parent, image, selected, platform)
            if output != target:
                raise ValueError('Unexpected rows export directory')
            return report
        report, target, index = batch.obtain(driver, inputs, convert, None)
    else:
        report, target = _convert(driver, folder, image, selected, platform)
    return _verify(report, target, declarations, paths, image, before, previous, roots,
                   index=index, expected=expected)


def _verify(report, target, declarations, paths, image, before, previous, root_owners, *,
            retained_help=None, index=None, expected=None):
    if index is None:
        index = partial_baseline.scan(target)
    index.pop('manifest.json', None)
    if set(index) != set(paths) | {d['path'] for d in declarations.values()}:
        return None
    files = {path: frozen_bytes(target, path, row) for path, row in index.items()}
    if expected is not None and files != {**before, **expected}:
        raise ValueError('Historical rows differ from verified form edits')
    roots, records, templates, predefined = {}, {}, set(), set()
    for oid, definition in declarations.items():
        name = definition['path']
        identity, node = export_xml.declaration(files[name].decode('utf-8-sig'))
        if identity != (definition['kind'], oid, definition['name']):
            return None
        records[oid] = dict(definition, node=node)
        if oid in root_owners:
            roots[oid] = name
        elif definition['kind'] == 'Template':
            templates.add(oid)
    externals = {path: key for path, key in paths.items() if key not in records}
    streams = {key: image[key] for key in externals.values()}
    if export_coverage.require_complete_export(streams, records, files) != externals:
        return None
    for name, key in externals.items():
        if name.endswith('/Ext/Predefined.xml'):
            kind = declarations[key.partition('.')[0]]['kind']
            for raw, xml in ((previous[key], before[name]), (image[key], files[name])):
                if native_predefined_reader.read(raw, kind) != dict(predefined_rebinding.xml_values(xml).values()):
                    return None
            predefined.add(key)
    if retained_help:
        # A single help asset expands to an XML descriptor and localized HTML.
        # Count it once only after proving the whole compound output unchanged.
        help_paths = {p for p,k in externals.items() if k == retained_help}
        if (not help_paths or previous[retained_help] != image[retained_help]
                or any(files[p] != before[p] for p in help_paths)):
            return None
        externals = {p:k for p,k in externals.items() if p not in help_paths}
        externals[retained_help] = retained_help
    table, = report['tables']
    if (table['metadata_xml_rows'] != len(records)
            or not _coverage(table, roots, externals, predefined, templates, retained_help)):
        return None
    return {path: files[path] for path in paths}


def verify_owner(driver, data, oid, target, files, before, platform):
    """Require a complete exact readback, including untouched owner files."""
    owner = data['objects'][oid]
    keys = set(owner['entries'])
    help_key = oid+'.1' if owner['definition']['kind'] == 'CommonForm' and oid+'.1' in keys else None
    paths = {p:k for k in keys for p in data['entries'][k]['outputs']}
    with TemporaryDirectory(dir=driver.work) as work:
        report, xml = _convert(driver, Path(work), target, set(paths.values()), platform)
        actual = _verify(report, xml, {oid: owner['definition']}, paths, target, files, before, {oid},
                         retained_help=help_key)
    if actual != {p:files[p] for p in paths}:
        raise ValueError('Direct XML readback differs from requested owner files')


def project(driver, data, source, prior, state, old, new, bodies, selected, paths, *, header=None, expected=None):
    """Return a proven pair or leave verification to the existing CF route."""
    keys = set(paths.values())
    owners = {data['entries'][k]['owner_id'] for k in keys}
    declarations = {oid: data['objects'][oid]['definition'] for oid in owners}
    root = data['root_id']
    if not keys or root in owners:
        return None
    for key in keys - owners:
        oid, _, suffix = key.partition('.')
        if oid not in owners:
            return None
        route = native_streams.routes(declarations[oid]['kind']).get('.' + suffix)
        if not route or route['codec'] not in ('Module', 'ManagedForm', 'Template', 'Predefined'):
            return None
    budget = limits.ContextBudget(driver.work)
    budget.check_index(state, bodies | selected)
    previous = {k: old(k)[1] for k in keys}
    if any(digest(raw) != prior['entries'][k] for k, raw in previous.items()):
        raise ValueError('Frozen record differs from its native index')
    before = {p: frozen_bytes(source, p, data['files'][p]) for p in paths}

    def checked(key):
        packed, raw = new(key)
        fingerprints = header if header is not None and key in ('root','version') else state['entries']
        if digest(raw) != fingerprints[key]:
            raise ValueError('Config record differs from its native index')
        return packed, raw

    image, _ = fragment_image(checked, state['objects'], bodies, selected, budget=budget)
    platform = state['platform']
    try:
        # Use the actual target registration even for a nested form or template.
        chains = [native_owner_paths.owner_chain(data, oid) for oid in owners]
        proven = native_owner_paths.declarations(data, lambda k: (None, image[k]), platform,
                                                 chains, None, label='Config selection')
        if {oid: dict(kind=kind, name=name, path=path) for oid, kind, name, path in proven} != declarations:
            if header is not None:
                raise ValueError('Historical selection differs from native registration')
            return None
        roots = {oid for oid in owners if data['objects'][oid]['parent_id'] == root}
        with TemporaryDirectory(dir=driver.work) as work:
            after = verified_conversion(driver, Path(work), image, keys | owners, platform,
                                        declarations, paths, before, previous, roots, expected=expected)
    except (ValueError, KeyError, TypeError, ParseError):
        if header is not None:
            raise
        return None
    return (before, after) if after is not None else None
