"""Reverse CFE export and recovery using a supplied compiler and native evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from crs_tools.changes import (
    calculation_base_plans, extension_adopted_type, extension_form_properties,
    extension_grouped_properties, extension_image, extension_property_states,
    zero_subkonto_predefined as zero_accounts,
)
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.exports import calculation_predefined_export as calculations
from crs_tools.exports import configuration_export, external_form_export
from crs_tools.exports.export_files import write_selected
from crs_tools.formats import native_metadata
from crs_tools.metadata import metadata_structure
from crs_tools.runtime import platform_profiles


def extension_files(directory):
    files=configuration_export.index_files(directory,exclude={'ConfigDumpInfo.xml'})
    return files.select(source_paths(files))


def source_paths(files):
    return (name for name in files if name!='ConfigDumpInfo.xml' and not name.startswith('.ibcmd/'))


def recoverable_extension_export(compiler,candidate,platform,output):
    try:
        return compiler.export_extension(candidate,output,platform)
    except CompilationRejected as error:
        if error.codes=={'opaque_export_refused'} and error.report is not None:
            recovered=external_form_export.recover_cfe(candidate,output,platform,error.report,compiler=compiler)
            if recovered is not None:
                return recovered
        report=recover_projected_records(compiler,candidate,platform,output,error)
        if report is None:
            raise
        return report


def reverse_export(compiler,candidate,platform,output):
    from crs_tools.compiler import platform_export
    from crs_tools.exports import platform_fallback
    from crs_tools.storage.frozen_inputs import file_stamp
    fresh = platform_export.fallback_tool() and not output.exists() and not output.is_symlink()
    prior = file_stamp(candidate) if fresh else None
    try:
        report=recoverable_extension_export(compiler,candidate,platform,output)
    except CompilationRejected as error:
        if not fresh or error.codes not in ({'entry_export_failed'}, {'opaque_export_refused'}):
            raise
        if file_stamp(candidate) != prior:
            raise ValueError('CFE changed during primary export') from error
        report = platform_fallback.extension(compiler, candidate, output, platform, error)
        # The platform already emitted its own property states. Only ibcmd-rs
        # projections need the XML repairs below.
        return extension_files(output),report
    report=external_form_export.recover_cfe(candidate,output,platform,report)
    files = extension_files(output)
    restored=extension_property_states.restore_assignment_states(candidate,files,report)
    if platform_profiles.legacy(platform):
        restored.update(extension_form_properties.restore_export(candidate,files,report))
    if restored:
        write_selected(output,restored,restored.keys())
        files = extension_files(output)
    return files,report


def recover_projected_records(compiler, source, platform, output, error):
    """Recover verified records after a strict export of a temporary CFE."""
    from crs_tools.changes import form_conditional_appearance as conditional
    from crs_tools.changes import graphical_picture_references
    from crs_tools.exports import legacy_constant_export as constant_export
    from crs_tools.exports.managed_form_export import CONDITIONAL_REJECTION, FAILED_LAYOUT, managed_layout_paths
    from crs_tools.exports.legacy_form_visual_export import project_implicit_panels, verified_attributes

    if not error.codes or not error.codes <= {'entry_export_failed', 'opaque_export_refused'} or error.report is None:
        return None
    report = error.report
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != output.resolve()):
        return None
    entries = report['export']['storage']['entries']
    rows = {row['logical_key']: row for row in entries}
    if len(rows) != len(entries):
        return None
    failed = {key for key, row in rows.items() if row['disposition'] == 'failed'}
    layouts = managed_layout_paths(rows, output)
    adoption_errors={}
    for key in failed-layouts.keys():
        for handler in (extension_property_states,extension_adopted_type,extension_grouped_properties):
            rejected=handler.rejected_property(key,rows[key])
            if rejected is not None:
                adoption_errors[key]=handler,rejected
                break
    picture_failures={}
    graphical_exports={'0':('Template','graphical scheme'),'7':('Flowchart','business process flowchart')}
    for key in failed-layouts.keys()-adoption_errors.keys():
        owner,_,suffix=key.partition('.')
        if suffix not in graphical_exports:
            continue
        rejection=adoption_errors.get(owner)
        outputs=rows.get(owner,{}).get('outputs',())
        declaration=rejection[1][0] if rejection else outputs[0] if len(outputs)==1 else None
        if not declaration or not declaration.endswith('.xml'):
            continue
        resource,description=graphical_exports[suffix]
        if resource=='Flowchart' and not declaration.startswith('BusinessProcesses/'):
            continue
        path=declaration.removesuffix('.xml')+'/Ext/'+resource+'.xml'
        expected=f'failed to extract {description} from source asset {path}'
        message=(rows[key].get('message') or '').replace('\\','/')
        if message in (expected, expected+': unknown standard flowchart picture'):
            picture_failures[key]=path
    opaque = {key for key, row in rows.items() if row['disposition'] == 'opaque'}
    task_owners={key for key in opaque if extension_property_states.opaque_task(rows[key])}
    constants = {key for key in opaque if '.' not in key and not rows[key]['outputs'] and rows[key].get('part_count') == 1
                 and 'metadata_source.constant.unknown.legacy_option_none' in (rows[key].get('message') or '')}
    calculation_owners = {key for key in opaque if '.' not in key and not rows[key]['outputs']
                          and rows[key].get('part_count')==1 and rows[key]['logical_name']==key
                          and 'metadata_source.chartofcalculationtypes.unknown.legacy_option_none' in (rows[key].get('message') or '')}
    account_entries=zero_accounts.opaque_accounts(rows) if platform_profiles.legacy(platform) else {}
    if not (failed or opaque) or failed-layouts.keys()-picture_failures.keys()!=adoption_errors.keys():
        return None
    image = extension_image.read(source)
    projections = {}
    panels = {}
    replacements = {}
    constant_proofs = {}
    adoption_proofs = {}
    picture_proofs={}
    with extension_image.open_records(source, image) as native:
        inherited_templates={key for key,(handler,rejected) in adoption_errors.items()
                             if handler is extension_property_states and rejected.path is None}
        template_owners={}
        try:
            if inherited_templates:
                paths,template_owners=extension_property_states.inherited_template_paths(
                    native,image.manifest.root_id,inherited_templates,rows)
                for key,path in paths.items():
                    adoption_errors[key]=extension_property_states,extension_property_states.PropertyProjection(
                        path,extension_property_states.STATE_IDS['Template'])
            calculation_decls,updates=calculation_base_plans.export_projections(native,image.manifest.root_id,calculation_owners,platform)
        except (ValueError,KeyError):
            return None
        calculation_entries = calculations.opaque_calculation_entries(rows,calculation_decls)
        if opaque != constants | calculation_decls.keys() | calculation_entries.keys() | account_entries.keys() | task_owners | template_owners.keys():
            return None
        replacements.update(updates)
        calculation_proofs, updates = calculations.projection_inputs(rows, calculation_entries, output, native.__getitem__,calculation_decls)
        if calculation_proofs.keys() != calculation_entries.keys():
            return None
        replacements.update(updates)
        account_proofs=zero_accounts.projection_inputs(account_entries,native.__getitem__,platform)
        if account_proofs.keys()!=account_entries.keys():
            return None
        if constants:
            try:
                for key, projection in constant_export.project_cfe_constants(native, image.manifest.root_id,
                                                                             platform, constants).items():
                    replacements[key], constant_proofs[key] = projection
            except (ValueError, KeyError):
                return None
        for key in sorted(failed|task_owners):
            message = rows[key].get('message','')
            raw = native[key]
            if key in picture_failures:
                root=image.manifest.root_id
                pictures=graphical_picture_references.registered_pictures(raw,native,root,platform)
                replacement,proof=graphical_picture_references.project_native(raw,pictures)
                if not proof:
                    return None
                replacements[key]=replacement
                picture_proofs[key]=proof
                continue
            if key not in layouts:
                handler,rejected=adoption_errors.get(key,(extension_property_states,extension_property_states.PropertyProjection(None,None)))
                proof=handler.projection(key,rejected,raw)
                if proof is None:
                    return None
                adoption_proofs[key]=handler,proof
                replacements[key]=proof[0]
                continue
            panel = project_implicit_panels(raw) if FAILED_LAYOUT in message else None
            if panel is not None:
                panels[key] = layouts[key]
                raw = panel.stream
            elif CONDITIONAL_REJECTION not in message:
                return None
            projection = conditional.project(raw)
            if projection is not None:
                projections[key] = projection
                raw = projection.stream
            elif panel is None:
                return None
            replacements[key] = raw
        styles = (conditional.exported_style_colors(output,rows)
                  if any(conditional.color_style_tokens(item.settings,item.scopes)
                         for item in projections.values()) else None)
        with TemporaryDirectory(prefix='cfe-projected-export-', dir=compiler.work) as temporary:
            folder = Path(temporary)
            projected, exported = folder/'projected.cfe', folder/'xml'
            prior=extension_files(output) if output.is_dir() else {}
            unbound={owner for owner,_,_,slot,_,_ in account_proofs.values() if slot.value==native_metadata.ZERO}
            donor=None
            if unbound:
                donor,donor_records=zero_accounts.compiler_donor(compiler,folder,platform,configuration_xml=prior['Configuration.xml'])
            replacements.update(zero_accounts.projection_updates(account_proofs,donor,unbound_only=True))
            export_donor=(donor,donor_records[donor]) if donor else None
            extension_image.restore_packed(source,image,source,image,set(),projected,replacements=replacements,
                                           export_donor=export_donor)
            try:
                result=compiler.export_extension(projected,exported,platform)
            except CompilationRejected as error:
                result=error.report or {}
                temporary_rows=result.get('export',{}).get('storage',{}).get('entries',())
                unsupported={row['logical_key'] for row in temporary_rows if row['disposition']!='supported'}
                if (donor is None or error.codes!={'opaque_export_refused'} or unsupported!={donor}
                        or Path(result.get('input','')).resolve()!=projected.resolve()
                        or Path(result.get('output_dir','')).resolve()!=exported.resolve()):
                    raise
            files = extension_files(exported)
            storage=result['export']['storage']
            exported_rows={row['logical_key']:row for row in storage['entries']}
            if donor:
                auxiliary=exported_rows.pop(donor)
                path=metadata_structure.folder('ChartOfCharacteristicTypes')+'/'+zero_accounts.donor_name(donor)+'.xml'
                supported=auxiliary['disposition']=='supported' and auxiliary['outputs']==[path]
                opaque_donor=(auxiliary['disposition']=='opaque' and not auxiliary['outputs']
                              and 'metadata_source.chartofcharacteristictypes.' in auxiliary.get('message',''))
                if (not (supported or opaque_donor) or auxiliary['logical_name']!=donor or auxiliary['part_count']!=1):
                    raise ValueError('Auxiliary CFE account declaration differs from the export projection')
                files=files.select(files.keys()-{path})
                storage['entries'].remove(auxiliary)
                for count in (auxiliary['disposition'],'physical_entries','logical_entries'):
                    storage[count]-=1
                result['export']['files_written']-=int(supported)
                for owner in unbound:
                    declaration,=rows[owner]['outputs']
                    files[declaration]=zero_accounts.restore_projected_owner(files[declaration],prior[declaration],donor)
                    exported_rows[owner]['packed_bytes']=rows[owner]['packed_bytes']
            rendered_types=constant_export.render_projected_types(compiler,files['Configuration.xml'],platform,
                                                                  constant_proofs)
            if exported_rows.keys() != rows.keys():
                raise ValueError('Projected CFE export changed native inventory')
            for key,path in template_owners.items():
                if exported_rows[key]['disposition']!='supported' or exported_rows[key]['outputs']!=[path]:
                    raise ValueError('Projected CFE export omitted the confirmed template owner: '+path)
            recovered = {}
            for key in failed|task_owners:
                if key in picture_proofs:
                    path=picture_failures[key]
                    row=exported_rows[key]
                    if row['disposition']!='supported' or path not in row['outputs'] or path not in files:
                        raise ValueError('Projected CFE export omitted the confirmed graphical resource: '+path)
                    files[path]=graphical_picture_references.restore_xml(files[path],picture_proofs[key])
                    row.update(packed_bytes=rows[key]['packed_bytes'],message='Recovered verified CFE graphical picture')
                    continue
                if key in adoption_proofs:
                    handler,proof=adoption_proofs[key]
                    path,xml=handler.restore_xml(files,exported_rows,key,proof)
                    files[path]=xml
                    exported_rows[key].update(packed_bytes=rows[key]['packed_bytes'],
                                              message='Recovered a verified adopted CFE property')
                    continue
                path = layouts[key]
                row = exported_rows[key]
                if row['disposition'] != 'supported' or path not in row['outputs'] or path not in files:
                    raise ValueError('Projected CFE export omitted the confirmed form: '+path)
                xml = conditional.restore(files[path],projections[key],styles=styles) if key in projections else files[path]
                if not verified_attributes(ElementTree.fromstring(xml),native[key]):
                    raise ValueError('Recovered CFE form attributes differ from native data: '+path)
                files[path] = xml
                row.update(packed_bytes=rows[key]['packed_bytes'],message='Recovered verified CFE form')
                if key in projections:
                    recovered[key] = path
            for key, proof in constant_proofs.items():
                row = exported_rows[key]
                path = f'Constants/{proof[1]}.xml'
                if row['disposition'] != 'supported':
                    raise ValueError('Projected CFE export omitted the confirmed constant: '+path)
                files.update(constant_export.assemble_bundle(exported, path, set(row['outputs']), proof,
                                                            group_type_sets=False,type_xml=rendered_types.get(key)))
                row.update(packed_bytes=rows[key]['packed_bytes'],message='Recovered verified CFE constant')
            calculation_declarations=calculation_base_plans.restore_xml(files,exported_rows,calculation_decls,native,platform)
            for key, (path, xml) in calculation_declarations.items():
                files[path]=xml
                exported_rows[key].update(packed_bytes=rows[key]['packed_bytes'],message='Recovered verified base calculation plans')
            calculation_files = calculations.projected_outputs(calculation_proofs,list(exported_rows.values()),files.__getitem__)
            if calculation_files.keys() != calculation_proofs.keys():
                raise ValueError('Projected CFE export omitted a predefined calculation resource')
            for key, (path, xml) in calculation_files.items():
                files[path] = xml
                exported_rows[key].update(packed_bytes=rows[key]['packed_bytes'],message='Recovered verified native calculation links')
            account_files=zero_accounts.projected_outputs(account_proofs,list(exported_rows.values()),files.__getitem__)
            if account_files.keys()!=account_proofs.keys():
                raise ValueError('Projected CFE export omitted predefined accounts without subkonto')
            for key,(path,xml) in account_files.items():
                files[path]=xml
                exported_rows[key].update(packed_bytes=rows[key]['packed_bytes'],message='Recovered predefined accounts without subkonto')
            if not prior.keys() <= files.keys() or any(not configuration_export.file_equal(path,prior,files) for path in prior):
                raise ValueError('Projected CFE export changed other files')
            if extension_image.stamp(Path(source).stat()) != image.stamp:
                raise ValueError('Source CFE changed during projected export')
            write_selected(output,files,files.keys()-prior.keys())
    result.update(ok=True,errors=[],input=str(Path(source).resolve()),output_dir=str(output.resolve()),
                  recovered_form_appearance=recovered)
    grouped_properties={key:proof.path for key,(handler,proof) in adoption_proofs.items()
                        if handler is extension_grouped_properties}
    if grouped_properties:
        result['recovered_grouped_properties']=grouped_properties
    if panels:
        result['recovered_form_panels'] = panels
    if constant_proofs:
        result['recovered_composite_constants'] = {key:f'Constants/{proof[1]}.xml' for key,proof in constant_proofs.items()}
    if calculation_files:
        result['recovered_calculation_predefined'] = {key:path for key,(path,_) in calculation_files.items()}
    if calculation_declarations:
        result['recovered_calculation_declarations'] = {key:path for key,(path,_) in calculation_declarations.items()}
    if account_files:
        result['recovered_zero_subkonto']={key:path for key,(path,_) in account_files.items()}
    if picture_proofs:
        result['recovered_graphical_pictures']={key:picture_failures[key] for key in picture_proofs}
    return result
