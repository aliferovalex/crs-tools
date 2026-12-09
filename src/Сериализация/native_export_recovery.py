"""Recover verified native exports and retain their original version bindings."""

from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import configuration_export
import export_coverage
import module_asset_export
import repository_cache
import resource_limits as limits
from root_prefix_projection import source_stamp


def template_destination(directory, key, rows):
    owner = key.removesuffix('.0')
    outputs = rows.get(owner, {}).get('outputs', ())
    if len(outputs) != 1 or not outputs[0].endswith('.xml'):
        return None
    declaration = outputs[0]
    identity = module_asset_export.owner_declaration(directory, declaration, owner)
    if not identity or identity[0] not in ('Template', 'CommonTemplate'):
        return None
    root = ET.parse(module_asset_export.export_path(directory, declaration)).getroot()
    kind = root[0].findtext(export_coverage.Q+'Properties/'+export_coverage.Q+'TemplateType')
    return kind, declaration.removesuffix('.xml')+'/Ext/Template.xml'


def output_bytes(output, name):
    file = module_asset_export.export_path(output, name)
    if not file.is_file() or file.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Missing or oversized recovered output')
    return file.read_bytes()


def can_recover(content_code, raw):
    import graphical_template_export
    import spreadsheet_template_export

    project = {'8': graphical_template_export.project, '0': spreadsheet_template_export.project}.get(content_code)
    return project is not None and project(raw) is not None


def declaration_projection(raw, oid, kind, *, defined_types=None):
    if kind == 'Constant':
        import legacy_constant_export as decoder

        folder = 'Constants'
        projected = decoder.project(raw, oid)
        if projected is None:
            projected = decoder.project_composite(raw, oid, defined_types or {})
    elif kind == 'ExchangePlan':
        import legacy_exchange_plan_export as decoder

        folder = 'ExchangePlans'
        projected = decoder.project(raw, oid)
    elif kind == 'DataProcessor':
        import processor_fill_export as decoder

        folder = 'DataProcessors'
        projected = decoder.project(raw, oid)
    elif kind == 'Task':
        import task_template_export as decoder

        folder = 'Tasks'
        projected = decoder.project(raw, oid)
    elif kind == 'ChartOfCharacteristicTypes':
        import characteristic_type_fill_export as decoder

        folder = 'ChartsOfCharacteristicTypes'
        projected = decoder.project(raw, oid)
    elif kind == 'FilterCriterion':
        import filter_criterion_export as decoder

        folder = 'FilterCriteria'
        projected = decoder.project(raw, oid, defined_types or {})
    else:
        import owner_declaration_export as decoder

        folder = decoder.PROFILES[kind][0]
        projected = decoder.project(raw, oid, kind)
    if projected is None:
        return None
    replacement, proof = projected
    return replacement, (f'{folder}/{proof[1]}.xml', proof, decoder)


def supplement(compiler, source, directory, platform, report, *, indexed):
    from calculation_form_export import replace_index
    from export_snapshot import write_files
    from ibcmd_backend import open_cf_records, replace_records, root_identity
    import characteristic_type_fill_export
    import graphical_template_export
    import spreadsheet_template_export
    import filter_criterion_export
    import legacy_constant_export
    import native_type_set_export

    decoders = {
        'GraphicalSchema': (graphical_template_export, ''),
        'SpreadsheetDocument': (spreadsheet_template_export, spreadsheet_template_export.FORMAT_PLAN_ERROR),
    }
    section = report.get('export', {})
    storage = section.get('storage', {})
    rows = {row['logical_key']: row for row in storage.get('entries', ())}
    failed = [key for key, row in rows.items()
              if key.endswith('.0') and row['disposition'] == 'failed' and not row['outputs']]
    opaque = {key: kind for key, row in rows.items()
              if '.' not in key and row['disposition'] == 'opaque' and not row['outputs'] and row.get('part_count') == 1
              for kind in ('Constant', 'ExchangePlan', 'DataProcessor', 'Task', 'ChartOfCharacteristicTypes', 'Catalog', 'Document')
              if any(f'metadata_source.{kind.lower()}.{code}' in (row.get('message') or '')
                     for code in ('unknown.legacy_option_none',) + (('invariant.owner_graph_owned_child',
                         'malformed.owner_graph_header') if kind in ('Catalog', 'Document') else ()))}
    filters = {key for key, row in rows.items()
               if '.' not in key and row['disposition']=='opaque' and not row['outputs'] and row.get('part_count')==1
               and any(code in (row.get('message') or '') for code in filter_criterion_export.DIAGNOSTICS)}
    if not failed and not opaque and not filters:
        return
    directory = Path(directory).resolve()
    stamp = source_stamp(source)
    replacements, candidates, recovered = {}, {}, {}
    with open_cf_records(source, file_backed=True) as read:
        defined_types = {}
        constant_types = {}
        typed_bodies = {}
        wanted = set()
        constant_wanted = set()
        typed_candidates = {key: legacy_constant_export for key, kind in opaque.items() if kind == 'Constant'}
        typed_candidates.update(dict.fromkeys(filters, filter_criterion_export))
        for key, decoder in typed_candidates.items():
            try:
                body = read(key)[1]
                references = decoder.requested_types(body, key)
                if references:
                    wanted.update(references)
                    if decoder is legacy_constant_export:
                        constant_wanted.update(references)
                    typed_bodies[key] = body
            except (ValueError, KeyError):
                continue
        if wanted:
            try:
                root = str(root_identity(read('root')[1]))
                defined_types = native_type_set_export.registered_type_sets(lambda key: read(key)[1], root,
                                                                            rows.keys(), platform, wanted)
            except (ValueError, KeyError):
                pass
        if constant_wanted:
            try:
                root = str(root_identity(read('root')[1]))
                direct = native_type_set_export.registered_direct_references(lambda key: read(key)[1],root,
                                                                             rows.keys(),platform,constant_wanted)
                if defined_types.keys() & direct.keys():
                    raise ValueError('Ambiguous native composite type identity')
                constant_types = defined_types | direct
            except (ValueError, KeyError):
                pass
        if defined_types:
            opaque.update(dict.fromkeys(filters & typed_bodies.keys(), 'FilterCriterion'))
        for key, kind in opaque.items():
            try:
                raw = typed_bodies[key] if key in typed_bodies else read(key)[1]
                projected = declaration_projection(raw,key,kind,
                    defined_types=constant_types if kind=='Constant' else defined_types)
                if projected is None:
                    continue
                replacement, (path, proof, decoder) = projected
                if kind == 'Task':
                    proof = decoder.indexed_bindings(proof, read, directory, rows)
                replacements[key], candidates[key] = replacement, (path, proof, decoder)
            except (ValueError, KeyError, ET.ParseError):
                continue
        for key in failed:
            try:
                target = template_destination(directory, key, rows)
                if target is None:
                    continue
                kind, path = target
                if kind not in decoders:
                    continue
                decoder, diagnostic = decoders[kind]
                if diagnostic and diagnostic not in (rows[key].get('message') or ''):
                    continue
                projected = decoder.project(read(key)[1])
                if projected is not None:
                    replacements[key], proof = projected
                    candidates[key] = path, proof, decoder
            except (ValueError, KeyError, ET.ParseError):
                continue
        if not candidates:
            return
        versions = repository_cache.versions(read('versions')[1])
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Recovery report was exported from another CF or directory')
    dropped = {key for key in rows if '.' in key and key not in candidates}
    replacements['versions'] = repository_cache.version_bytes({key: value for key, value in versions.items()
                                                                if key not in dropped})
    with TemporaryDirectory(prefix='native-export-recovery-', dir=compiler.work) as temporary:
        projection, output = Path(temporary)/'source.cf', Path(temporary)/'xml'
        replace_records(source, projection, replacements, dropped, file_backed=True)
        generated = compiler._stock_export(projection, output, platform, allow_partial=True, indexed=False)
        generated_rows = generated['export']['storage']['entries']
        successful = {row['logical_key'] for row in generated_rows if row['disposition']=='supported'}
        constant_proofs={key:proof for key,(_,proof,decoder) in candidates.items()
                         if key in successful and decoder is legacy_constant_export}
        try:
            rendered_types=(legacy_constant_export.render_projected_types(
                compiler,output_bytes(output,'Configuration.xml'),platform,constant_proofs) if constant_proofs else {})
        except ValueError:
            rendered_types={}
        alternate_bodies = {key: proof[2] for key, (_, proof, decoder) in candidates.items() if key in successful
                            and decoder is characteristic_type_fill_export and proof[2] is not None}
        alternate_files = {}
        if alternate_bodies:
            alternate_cf, alternate_output = Path(temporary)/'types.cf', Path(temporary)/'types'
            replace_records(projection, alternate_cf, alternate_bodies, file_backed=True)
            alternate = compiler._stock_export(alternate_cf, alternate_output, platform, allow_partial=True, indexed=False)
            alternate_files = {row['logical_key']: row['outputs'] for row in alternate['export']['storage']['entries']
                               if row['logical_key'] in alternate_bodies and row['disposition']=='supported'}
        physical = {path.relative_to(output).as_posix() for path in configuration_export.export_paths(output)}
        outputs = export_coverage.companion_outputs({row['logical_key']: row['outputs'] for row in generated_rows},
                                                    physical, lambda name: output_bytes(output, name))
        for row in generated_rows:
            key = row['logical_key']
            if key not in candidates or row['disposition'] != 'supported':
                continue
            path, proof, decoder = candidates[key]
            try:
                if key in alternate_bodies:
                    if alternate_files.get(key) != [path]:
                        continue
                    recovered[key] = decoder.assemble_bundle(output, path, outputs[key], proof,
                                                             output_bytes(alternate_output, path))
                elif key in rendered_types:
                    recovered[key] = decoder.assemble_bundle(output, path, outputs[key], proof,type_xml=rendered_types[key])
                else:
                    recovered[key] = decoder.assemble_bundle(output, path, outputs[key], proof)
            except (ValueError, ET.ParseError):
                continue
    if not recovered:
        return
    if source_stamp(source) != stamp:
        raise ValueError('The source CF changed during export recovery')
    edits = {name: (key, None, raw) for key, files in recovered.items() for name, raw in files.items()}
    if len(edits) != sum(map(len, recovered.values())):
        raise ValueError('Recovered export paths overlap')
    for name in edits:
        module_asset_export.export_path(directory, name)
    index = replace_index(directory, source, edits, versions=versions) if indexed else None
    write_files(directory, {name: raw for name, (_, _, raw) in edits.items()}, exclusive=True, file_backed=True)
    for key, files in recovered.items():
        storage[rows[key]['disposition']] -= 1
        storage['supported'] += 1
        rows[key].update(disposition='supported', outputs=sorted(files), message='Recovered verified native export')
    section['files_written'] += len(edits)
    if recovered.keys() & set(failed):
        failures = storage['failed']
        report.update(ok=not failures, errors=[dict(code='entry_export_failed',
            message=f'{failures} CF storage entries could not be exported')] if failures else [])
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
