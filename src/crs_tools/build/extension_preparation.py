"""Compile and verify offline CFE changes with the common Python compiler."""
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Optional
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from crs_tools.changes import calculation_base_plans
from crs_tools.exports import calculation_predefined_export as calculations
from crs_tools.exports import configuration_export
from crs_tools.metadata import metadata_structure
from crs_tools.changes import extension_adopted_type
from crs_tools.changes import extension_grouped_properties
from crs_tools.changes import extension_assignments
from crs_tools.changes import extension_predefined
from crs_tools.changes import extension_body_relations, role_name_projection
from crs_tools.changes import extension_external_functions
from crs_tools.changes import extension_form_properties
from crs_tools.changes import extension_identity_projection
from crs_tools.changes import extension_image
from crs_tools.changes import extension_lifecycle
from crs_tools.formats import module_stream
from crs_tools.changes import extension_property_states
from crs_tools.changes import extension_properties
from crs_tools.changes import extension_repository_base
from crs_tools.changes import extension_resource_relations
from crs_tools.build import extension_scoped_records
from crs_tools.exports import export_coverage
from crs_tools.exports.export_files import write_selected
from crs_tools.exports.extension_export import extension_files, recoverable_extension_export, reverse_export
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_streams
from crs_tools.formats import native_storage_file
from crs_tools.changes import object_resources
from crs_tools.runtime import platform_profiles
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.changes import zero_subkonto_predefined as zero_accounts


# Documented releases that introduced both own and adopted objects in extensions.
CFE_OBJECT_MINIMUM = {
    'IntegrationService': (8, 3, 20),
    'ExternalDataSource': (8, 3, 24),
    'BusinessProcess': (8, 3, 25),
    'Task': (8, 3, 25),
}
OWN_OBJECT_MINIMUM = {
    'Bot': (8, 5, 5),
    'WebSocketClient': (8, 5, 5),
}
OWN_OBJECT_COMPATIBILITY = {'DefinedType': 80320}


def retained_projection_context(files,image,platform):
    from crs_tools.changes.value_name_projection import provider_path

    if any(provider_path(path) or inline_module_owner(path) for path in files):
        return True
    charts=calculations.FOLDER+'/'
    accounts=zero_accounts.FOLDER+'/'
    for path in files:
        if path.startswith((charts,accounts)) and path.count('/')==1 and path.endswith('.xml'):
            document=ElementTree.fromstring(files[path])
            if len(document)==1:
                owner=document[0].get('uuid','')
                if path.startswith(charts) and owner in image.records:
                    return True
                if path.startswith(accounts) and owner in image.records and platform_profiles.legacy(platform):
                    return True
    return False


def verify_export(actual,expected,*,reference='target'):
    if actual.keys()!=expected.keys():
        paths=sorted(actual.keys()^expected.keys())
        raise ValueError(f'CFE reverse export file set differs from {reference}: '+', '.join(paths[:20]))
    for path in sorted(expected):
        if not configuration_export.file_equal(path,expected,actual):
            raise ValueError(f'CFE reverse export differs from {reference}: '+path)


def project_composite_constant_xml(before, after, key):
    from crs_tools.changes import metadata_type_references as types
    from crs_tools.changes.native_type_set_export import is_direct_reference
    from crs_tools.formats.xml_type_text import Q as TYPE_Q

    current = extension_properties.declaration(after,key,'Constant',None)
    type_path = configuration_export.Q+'Properties/'+configuration_export.Q+'Type'
    new = current[2].find(type_path)
    if new is None or new.attrib or (new.text or '').strip():
        return None
    references = new.findall(TYPE_Q+'TypeSet')
    if any(not (types.declared_type(child,current[1]) or '').startswith('cfg:DefinedType.') for child in references):
        return None
    primitives = {}
    for child in new.findall(TYPE_Q+'Type'):
        name = types.type_qname(child,current[1])
        primitive = types.PRIMITIVE_XML_KEYS.get(name)
        if primitive is not None:
            primitives[child] = (name[1],primitive)
        elif is_direct_reference(types.declared_type(child,current[1]) or ''):
            references.append(child)
        else:
            return None
    if (len(primitives)+len(references)<2
            or len({key for _,key in primitives.values()})!=len(primitives)
            or any(child.tag not in xml_compare.TYPE_DECLARATIONS|xml_compare.TYPE_QUALIFIERS for child in new)):
        return None
    qualifiers={'string':TYPE_Q+'StringQualifiers','decimal':TYPE_Q+'NumberQualifiers',
                'dateTime':TYPE_Q+'DateQualifiers','BinaryData':TYPE_Q+'BinaryDataQualifiers',
                'base64Binary':TYPE_Q+'BinaryDataQualifiers'}
    expected_qualifiers={qualifiers.get(name) for name,_ in primitives.values()}
    used_qualifiers=[child for child in new if child.tag in xml_compare.TYPE_QUALIFIERS]
    if any(child.tag not in expected_qualifiers for child in used_qualifiers):
        return None
    first = next(iter(primitives)) if primitives else references[0]
    qualifier = qualifiers.get(primitives[first][0]) if primitives else None
    removed=(set(references)|primitives.keys())-{first}
    removed.update(child for child in used_qualifiers if child.tag!=qualifier)
    unchanged=False
    if before is not None:
        _,scopes,owner=extension_properties.declaration(before,key,'Constant',None)
        old=owner.find(type_path)
        unchanged=old is not None and xml_compare.canonical(old,scopes)==xml_compare.canonical(new,current[1])
    spans = xml_compare.element_spans(after,current[0],{new,*new})
    field_start,field_end = spans[new]
    cursor = xml_compare.XML_START_TAG.match(after,field_start).end()
    closing = after.rindex(b'</',cursor,field_end)

    def compact_spacing(gap):
        return gap if gap.strip() else re.sub(rb'\r?\n[ \t]*(?=\r?\n)',b'',gap)

    parts = [after[:cursor]]
    for child in new:
        start,end = spans[child]
        gap = after[cursor:start]
        if child not in removed:
            parts.extend((compact_spacing(gap),after[start:end]))
        elif gap.strip():
            parts.append(gap)
        cursor = end
    parts.extend((compact_spacing(after[cursor:closing]),after[closing:]))
    return b''.join(parts), new, current[1], unchanged


def composite_constant_compile_error(error):
    message=str(error)
    return ('only single-type Constant values are supported' in message
            or ('the loaded file does not export back to the edited tree' in message
                and ('Constants/' in message or 'Configuration.xml' in message)))


def compile_composite_constant_types(compiler, request, source, before, original, report, target, candidate,
                                     *, storage_format=None, replacement_origin=None):
    from crs_tools.changes import compiler_type_context
    from crs_tools.exports import legacy_constant_export as constant_export

    platform = request['platform']
    if original is None:
        original,report = reverse_export(compiler,source,platform,compiler.work/'constant-source-export')
    source_paths = report.get('recovered_composite_constants',{})
    inventory = configuration_export.inventory(target.base,file_backed=True,files=target)[2]
    working = compiler.work/'constant-projected-xml'
    working_files = target.select(target.keys())
    projected_keys = set()
    declarations = {}
    replacement_types = bool(replacement_origin and replacement_origin[3])
    for key,row in inventory.items():
        if row['kind']!='Constant' or not extension_lifecycle.is_own(row):
            continue
        path=row['path']
        raw=target[path]
        projected = project_composite_constant_xml(original[source_paths[key]] if key in source_paths else None,raw,key)
        if projected is None:
            continue
        working_files[path],field,scopes,unchanged = projected
        if not unchanged or replacement_types:
            declarations[key] = field,scopes
        projected_keys.add(key)
    if not projected_keys and not source_paths:
        return False
    compiled_patterns = {}
    if declarations:
        context = compiler_type_context.extension_context(target['Configuration.xml'],platform,'constant-type-context')
        compiled_patterns = compiler_type_context.compile_patterns(compiler,context,lambda:inventory,declarations,platform)
    projected_base = source
    if source_paths:
        with extension_image.open_records(source,before) as records:
            projections = constant_export.project_cfe_constants(records,before.manifest.root_id,platform,source_paths)
        projected_bodies = {key:body for key,(body,_) in projections.items()}
        projected_base = compiler.work/'constant-source.cfe'
        extension_image.restore_packed(source,before,source,before,set(),projected_base,replacements=projected_bodies)
    write_selected(working,working_files,working_files.keys())
    compiled = compiler.work/'constant-candidate.cfe'
    projected_request = {key:value for key,value in request.items() if key != 'base_version_storage'}
    _, image, _ = compile_verified(projected_request,projected_base,working,compiled,
        inside_identity_projection=True,replacement_origin=replacement_origin)
    packed, restored = set(), {}
    with extension_image.open_records(source,before) as records, extension_image.open_records(compiled,image) as current:
        for key in projected_keys:
            prior=records[key] if key in records else None
            updated = constant_export.restore_compiled_type(current[key],prior,key,compiled_patterns.get(key))
            if updated is None:
                packed.add(key)
            else:
                restored[key] = updated
    if packed or restored:
        extension_image.restore_packed(source,before,compiled,image,packed,candidate,
                                       replacements=restored,storage_format=storage_format)
    else:
        os.replace(compiled,candidate)
    return True


def form_appearance_records(compiler, source, image, original, report, target, platform):
    """Prepare verified rule and BSL edits, and collect layouts for compilation."""
    from crs_tools.changes import form_conditional_appearance as conditional
    from crs_tools.changes import module_commit
    from crs_tools.exports.legacy_form_visual_export import LAYOUT_PATH, MODULE_PATH, managed_layout_paths

    rows = {row['logical_key']: row for row in report['export']['storage']['entries']}
    layouts = managed_layout_paths(rows, original.base)
    recovered = report.get('recovered_form_appearance',{})
    selected = {}
    for key, path in layouts.items():
        if path not in original or path not in target:
            continue
        owner = path.removesuffix(LAYOUT_PATH)
        module = owner+MODULE_PATH
        layout_changed = not configuration_export.file_equal(path, original, target)
        module_changed = not configuration_export.file_equal(module, original, target)
        needs_projection = layout_changed and conditional.projection_needed(original[path],target[path])
        if ((layout_changed or module_changed) and (conditional.APPEARANCE_TOKEN in original[path] or needs_projection)
                and configuration_export.file_equal(owner+'.xml', original, target)):
            selected[key] = path, module, layout_changed, module_changed, needs_projection
    if not selected:
        return {}, {}, {}
    updates = {}
    projected_layouts = {}
    projected_paths = {}
    styles = {}
    with extension_image.open_records(source, image) as native:
        for key, (path, module, layout_changed, module_changed, needs_projection) in selected.items():
            raw = native[key]
            if not styles and (conditional.xml_uses_style_colors(original[path])
                               or conditional.xml_uses_style_colors(target[path])):
                styles = dict(source_styles=conditional.style_colors(original),target_styles=conditional.style_colors(target))
            if layout_changed and (key in recovered or needs_projection):
                edit = conditional.prepare_layout_change(path,raw,original[path],target[path],**styles)
                if edit is None:
                    continue
                updated = edit.updated
                if edit.staged is not None:
                    projected_layouts[key] = edit
            elif layout_changed:
                updated = conditional.edit_rules(raw,original[path],target[path],**styles)
            else:
                updated = raw if conditional.has_verified_rules(raw) else None
            if updated is None:
                continue
            if needs_projection:
                projected_paths[key] = path
            if module_changed:
                updated = module_commit.edit_embedded_form(compiler,key,module,raw,updated,
                    original.get(module,b''),target.get(module,b''),platform)
            updates[key] = updated
    return updates, projected_layouts, projected_paths


def compile_projected_forms(compiler, request, source, before, original, report, target,
                            candidate, platform, storage_format, *, replacement_origin=None):
    """Give the compiler the witnessed projection and restore the actual streams."""
    from crs_tools.changes import form_conditional_appearance as conditional
    from crs_tools.exports.legacy_form_visual_export import LAYOUT_PATH, MODULE_PATH, project_implicit_panels

    updates, projected_layouts, projected_paths = form_appearance_records(
        compiler,source,before,original,report,target,platform)
    appearance = report.get('recovered_form_appearance',{}) | projected_paths
    panels = report.get('recovered_form_panels',{})
    layouts = appearance | panels
    if not layouts:
        return None
    changed_owners = {key for key,path in layouts.items() if path not in target or not configuration_export.file_equal(
        path.removesuffix(LAYOUT_PATH)+'.xml',original,target)}
    removed = set()
    if changed_owners:
        _,_,target_inventory,_ = configuration_export.inventory(target.base,file_backed=True,files=target)
        removed = {key for key in changed_owners if key.removesuffix('.0') not in target_inventory}
    paths = {path for key,path in appearance.items() if key not in removed}
    paths |= {path.removesuffix(LAYOUT_PATH)+MODULE_PATH for path in paths}
    remaining = (original.keys()|target.keys())-paths
    projected_streams = {}
    panel_proofs = {}
    with extension_image.open_records(source,before) as native:
        for key,path in layouts.items():
            owner = path.removesuffix(LAYOUT_PATH)
            files_changed = not (configuration_export.file_equal(path,original,target)
                                 and configuration_export.file_equal(owner+MODULE_PATH,original,target))
            if key not in removed and (key in changed_owners or (
                    key in appearance and key not in updates and files_changed)):
                raise ValueError('CFE projected form requires verified layout and module changes: '+path)
            raw = conditional.compiler_base(native[key]) if key in appearance else native[key]
            if key in panels:
                proof = project_implicit_panels(raw)
                if proof is None:
                    raise ValueError('CFE implicit form panels changed during preparation: '+path)
                panel_proofs[key] = proof
                raw = proof.stream
            projected_streams[key] = raw
    if (storage_format is None and not projected_layouts
            and all(configuration_export.file_equal(path,original,target) for path in remaining)):
        if updates:
            extension_image.restore_packed(source,before,source,before,set(),candidate,replacements=updates)
        else:
            shutil.copyfile(source,candidate)
        return updates
    directory = compiler.work/'appearance-compiler-input'
    projected = compiler.work/'appearance-compiler-base.cfe'
    staged = compiler.work/'appearance-compiler-target.cfe'
    projected_image=extension_image.restore_packed(source,before,source,before,set(),projected,replacements=projected_streams)
    export = compiler.work/'appearance-compiler-base-xml'
    masked_report = recoverable_extension_export(compiler,projected,platform,export)
    masked = extension_files(export)
    for key, edit in projected_layouts.items():
        masked[layouts[key]] = edit.staged
    write_selected(directory,target,target.keys()-paths)
    write_selected(directory,masked,paths&masked.keys())
    options = dict(request['compiler'],base_cf=str(projected))
    with ibcmd_backend.Compiler(dict(request,compiler=options)) as second:
        try:
            compile_extension_with_resources(second,directory,staged,platform,original=masked,report=masked_report,
                                             source_image=projected_image)
        except ibcmd_backend.CompilationRejected as error:
            if not (masked_report.get('recovered_composite_constants') or composite_constant_compile_error(error)):
                raise
            parameters = dict(platform=platform,executable=options['executable'],
                              compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
            if not compile_composite_constant_types(second,parameters,projected,extension_image.read(projected),
                    extension_files(export),masked_report,extension_files(directory),staged,
                    storage_format=storage_format,replacement_origin=replacement_origin):
                raise
    image = extension_image.read(staged)
    if any(key in image.records or key.removesuffix('.0') in image.records for key in removed):
        raise ValueError('Compiled CFE retained a removed projected form')
    appearance_keys = set(updates)
    if projected_layouts or panels:
        with extension_image.open_records(staged,image) as native:
            for key, edit in projected_layouts.items():
                updates[key] = edit.restore(native[key],updated=updates[key])
            for key,proof in panel_proofs.items():
                if key in removed:
                    continue
                if key in updates:
                    raw = updates[key]
                    existing = project_implicit_panels(raw)
                    if existing is not None and existing.panels==proof.panels:
                        continue
                elif native[key]==proof.stream:
                    continue
                else:
                    raw = native[key]
                updates[key] = proof.restore(raw)
    keep = {key for key in layouts.keys()-updates.keys()-removed if image.records[key]!=before.records[key]}
    if keep or updates:
        extension_image.restore_packed(source,before,staged,image,keep,candidate,replacements=updates,
                                       storage_format=storage_format)
    else:
        shutil.copyfile(staged,candidate)
    return {key:updates[key] for key in appearance_keys}


def compound_resource_definition(files, path):
    filename=path.rpartition('/')[-1]
    codec='RawBinary' if filename=='Package.bin' else filename.removesuffix('.xml')
    if codec not in ('Help','Template','Picture','Predefined','WSDefinition','Flowchart','RawBinary'):
        return None
    suffix='/Ext/Package.bin' if codec=='RawBinary' else '/Ext/'+codec+'.xml'
    if path=='Ext/Help.xml':
        definition='Configuration.xml'
    elif path.endswith(suffix):
        definition=path.removesuffix(suffix)+'.xml'
    else:
        return None
    if definition not in files:
        return None
    raw=files[definition]
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Unsafe extension resource declaration')
    doc=ElementTree.fromstring(raw)
    q=configuration_export.Q
    if doc.tag!=q+'MetaDataObject' or len(doc)!=1:
        return None
    node=doc[0]
    kind=node.tag.removeprefix(q)
    template_type=node.findtext(q+'Properties/'+q+'TemplateType')
    if codec=='RawBinary':
        valid=kind=='XDTOPackage'
    elif codec=='WSDefinition':
        valid=kind=='WSReference'
    elif codec=='Flowchart':
        valid=kind=='BusinessProcess'
    elif codec=='Picture':
        valid=kind=='CommonPicture'
    elif codec=='Help':
        valid=any(route['codec']=='Help' for route in native_streams.routes(kind).values())
    elif codec=='Predefined':
        valid=extension_lifecycle.COMPOUND_RESOURCE_CODECS.get(kind)==codec and extension_lifecycle.is_own(dict(node=node))
    else:
        valid=kind in ('CommonTemplate','Template') and template_type in ('HTMLDocument','GraphicalSchema')
    if node.tag!=q+kind or not valid:
        return None
    if not node.get('uuid'):
        raise ValueError('Compound resource declaration lacks an identity: '+definition)
    return dict(id=node.get('uuid'),kind=kind,path=definition,node=node,template_type=template_type,codec=codec)


def compound_resources(outputs,files):
    resources={}
    for key,paths in outputs.items():
        if '.' not in key:continue
        for path in paths:
            record=compound_resource_definition(files,path)
            if record is None:continue
            route=object_resources.routes({record['id']:record},codecs={record['codec']}).get(key)
            if route is None or route['path']!=path or key in resources:
                raise ValueError('Invalid native compound resource binding: '+key)
            resources[key]=dict(record,route=route)
    return resources


VERIFIED_RESOURCE_FIELDS={'Help':'verified_help_streams','Predefined':'verified_predefined_streams',
                          'Flowchart':'verified_flowchart_streams','RawBinary':'verified_xdto_streams'}


def verified_streams(result):
    return {key:codec for codec,field in VERIFIED_RESOURCE_FIELDS.items() for key in result.get(field,())}


def record_verified_resources(result, resources):
    for codec,field in VERIFIED_RESOURCE_FIELDS.items():
        selected={key for key,record in resources.items() if record['codec']==codec}
        if selected:
            result[field]=sorted(selected|set(result.get(field,())))


def export_bindings(report,actual,selected,*,source=None,image=None):
    outputs={}
    for row in report['export']['storage']['entries']:
        key=row['logical_key']
        if key not in selected:
            continue
        paths=[name.replace('\\','/') for name in row['outputs']]
        if key in outputs or any(path not in actual for path in paths):
            raise ValueError('Invalid CFE export bindings for record: '+key)
        outputs[key]=sorted(paths)
    if outputs.keys()!=selected:
        raise ValueError('CFE export omitted changed native record bindings')
    if source is not None:
        resources=compound_resources(outputs,actual)
        if resources:
            with extension_image.open_records(source,image) as native:
                records={key:native[key] for key in resources}
                entries=export_coverage.require_complete_export(records,
                    {row['id']:row for row in resources.values()},actual,exact_streams=resources)
            for key,record in resources.items():
                paths={path for path,owner in entries.items() if owner==key}
                if record['codec'] in ('Help','Predefined','Flowchart') and (not set(outputs[key])<=paths
                        or paths!={path for path in actual if object_resources.matches(record['route'],path)}):
                    raise ValueError('CFE resource file set differs from its native stream: '+key)
                if record['codec']=='Predefined':
                    from crs_tools.metadata.native_predefined_reader import read
                    from crs_tools.changes.predefined_rebinding import xml_values

                    values=dict(xml_values(actual[record['route']['path']]).values())
                    if read(records[key],record['kind'])!=values:
                        raise ValueError('CFE predefined identities differ from the native stream: '+key)
                outputs[key]=sorted(set(outputs[key])|paths)
    return outputs


def changed_predefined(original,target,required=()):
    resources={}
    for path in original.keys()|target.keys():
        if not path.endswith('/Ext/Predefined.xml') or (path not in required and
                                                       configuration_export.file_equal(path,original,target)):
            continue
        record=compound_resource_definition(target,path)
        if record is None:
            continue
        (key,route),=object_resources.routes({record['id']:record},codecs={'Predefined'}).items()
        if route['path']!=path or key in resources:
            raise ValueError('Invalid native predefined resource binding: '+path)
        resources[key]=dict(record,route=route)
    return resources


def compile_extension_with_resources(compiler, directory, output, platform, *, original=None, report=None,
                                     source_image=None, allow_predefined_retry=True, stage_providers=True,
                                     allow_graphical_retry=True):
    """Compile a CFE with the verified retries for complete resources."""
    legacy_resources=allow_predefined_retry and platform_profiles.legacy(platform)
    accounts=legacy_resources and (Path(directory)/zero_accounts.FOLDER).is_dir()
    calculation_resources=legacy_resources and (Path(directory)/calculations.FOLDER).is_dir()
    if (accounts or calculation_resources) and original is None:
        original,report=reverse_export(compiler,compiler.base,platform,compiler.work/'predefined-source-export')
    recovered_calculations=(report or {}).get('recovered_calculation_predefined') if allow_predefined_retry else None
    recovered_declarations=(report or {}).get('recovered_calculation_declarations',{}) if allow_predefined_retry else {}
    recovered_accounts=(report or {}).get('recovered_zero_subkonto',{}) if allow_predefined_retry else {}
    target=extension_files(directory) if allow_predefined_retry and (
        recovered_calculations or recovered_declarations or recovered_accounts or accounts
        or (Path(directory)/calculations.FOLDER).is_dir()) else None
    target_declarations,declaration_xml=(calculation_base_plans.preparation_projections(target,recovered_declarations,original=original)
                                       if target is not None and platform_profiles.legacy(platform) else ({},{}))
    account_bodies={}
    account_resources=set()
    rebound_calculations=set()
    if calculation_resources:
        image=source_image or extension_image.read(compiler.base)
        with extension_image.open_records(compiler.base,image) as records:
            rebound_calculations=extension_predefined.rebound_calculation_resources(original,target,records)
    if accounts:
        image=source_image or extension_image.read(compiler.base)
        with extension_image.open_records(compiler.base,image) as records:
            account_bodies,account_resources,pending=extension_predefined.account_settings_updates(original,target,records,platform)
            if not pending:
                account_resources.update(extension_predefined.rebound_account_resources(original,target,records,platform))
        if pending:
            if not stage_providers:
                raise ValueError('Staged CFE still lacks a subkonto provider registration')
            extension_predefined.stage_account_providers(compiler,original,report,target,output,platform,pending,
                compile_target=compile_extension_with_resources,export_target=reverse_export)
            return original,report
    required=account_resources|rebound_calculations
    if target_declarations or recovered_calculations or recovered_declarations or recovered_accounts or account_bodies or required:
        if original is None:
            original,report=reverse_export(compiler,compiler.base,platform,compiler.work/'calculation-source-export')
            recovered_calculations=report.get('recovered_calculation_predefined')
            recovered_declarations=report.get('recovered_calculation_declarations',{})
            recovered_accounts=report.get('recovered_zero_subkonto',{})
            if recovered_declarations:
                target_declarations,declaration_xml=calculation_base_plans.preparation_projections(target,recovered_declarations)
        resources=changed_predefined(original,target,required)
        extension_predefined.recompile(compiler,original,target,output,platform,resources,source_image=source_image,
            compile_target=compile_extension_with_resources,export_target=reverse_export,recovered_calculations=recovered_calculations,
            recovered_declarations=recovered_declarations,target_declarations=target_declarations,declaration_xml=declaration_xml,
            recovered_accounts=recovered_accounts,account_bodies=account_bodies)
        return original,report
    try:
        compiler.compile_extension(directory,output,platform)
    except ibcmd_backend.CompilationRejected as error:
        diagnostic=str(error)
        retry_help='Ext/Help' in diagnostic
        retry_predefined=allow_predefined_retry and 'Ext/Predefined.xml' in diagnostic
        reverse_mismatch=diagnostic.startswith('ibcmd failed: the loaded file does not export back to the edited tree')
        missing_predefined=retry_predefined and diagnostic.startswith('ibcmd failed: the compiler wrote no entry for the edited files ')
        if (allow_graphical_retry and error.codes=={'load_failed'} and reverse_mismatch
                and 'Ext/Flowchart.xml' in diagnostic and not Path(output).exists()):
            if original is None:
                original,report=reverse_export(compiler,compiler.base,platform,compiler.work/'flowchart-source-export')
            flowcharts={key:path for key,path in (report or {}).get('recovered_graphical_pictures',{}).items()
                        if key.endswith('.7')}
            if flowcharts:
                from functools import partial

                compile_target=partial(compile_extension_with_resources,allow_predefined_retry=allow_predefined_retry,
                                       stage_providers=stage_providers,allow_graphical_retry=False)
                extension_scoped_records.compile_with_flowchart_pictures(
                    compiler,compiler.base,source_image or extension_image.read(compiler.base),original,
                    extension_files(directory),output,platform,flowcharts,compile_target=compile_target,report=report)
                return original,report
        if (error.codes!={'load_failed'} or not (retry_help or retry_predefined) or Path(output).exists()
                or not (reverse_mismatch or missing_predefined)):
            raise
        if original is None:
            original,report=reverse_export(compiler,compiler.base,platform,compiler.work/'resource-source-export')
        recovered_calculations=(report or {}).get('recovered_calculation_predefined')
        recovered_accounts=(report or {}).get('recovered_zero_subkonto',{})
        if retry_predefined:
            target=extension_files(directory)
            resources=changed_predefined(original,target)
            if resources or recovered_calculations or recovered_accounts:
                extension_predefined.recompile(compiler,original,target,output,platform,resources,
                    source_image=source_image,compile_target=compile_extension_with_resources,export_target=reverse_export,
                    recovered_calculations=recovered_calculations,recovered_accounts=recovered_accounts)
                return original,report
        if not retry_help or not recompile_help_streams(compiler,original,report,directory,output,platform,
                                                        source_image=source_image):
            raise
    return original,report


def recompile_help_streams(compiler, original, report, directory, output, platform, *, source_image=None):
    bindings={}
    for row in report['export']['storage']['entries']:
        paths=[path.replace('\\','/') for path in row['outputs']]
        if any(('/'+path).endswith('/Ext/Help.xml') for path in paths):
            bindings[row['logical_key']]=paths
    target=extension_files(directory)
    all_paths=original.keys()|target.keys()
    selected=set()
    for key,record in compound_resources(bindings,original).items():
        route=record['route']
        if route['path'] in target and any(object_resources.matches(route,path)
                and not configuration_export.file_equal(path,original,target) for path in all_paths):
            selected.add(key)
    if not selected:
        return False
    source=compiler.base
    image=source_image or extension_image.read(source)
    export_bindings(report,original,selected,source=source,image=image)
    with TemporaryDirectory(prefix='help-retry-',dir=compiler.work) as temporary:
        reduced=Path(temporary)/'without-edited-help.cfe'
        extension_image.restore_packed(source,image,source,image,set(),reduced,omitted=selected)
        options=dict(backend='ibcmd',executable=str(compiler.executable),base_cf=str(reduced))
        configuration=dict(compiler=options,compiler_timeout_seconds=compiler.timeout_seconds)
        with ibcmd_backend.Compiler(configuration) as backend:
            backend.compile_extension(directory,output,platform)
    return True


def inline_module_owner(path):
    if path.endswith('/Ext/CommandModule.bsl') and '/Commands/' in path:
        location=native_streams.module_source_path(path)
        if location and location[2]:
            return location[0]
    return None


def command_module_changes(source,target):
    owners={owner for path in target if (owner:=inline_module_owner(path))}
    if not any(path in source and path in target and not configuration_export.file_equal(path,source,target)
               for path in owners):
        return configuration_export.CommandModulePaths()
    before,after=(configuration_export.inventory(files.base,file_backed=True,files=files)[2]
                  for files in (source,target))
    return configuration_export.command_module_paths(before,after)


def verify_command_module_changes(modules,source_report,source,target_report,target,changes):
    previous=modules.bindings(target=False)
    current=modules.bindings(target=True)
    for report,files,expected in ((source_report,source,previous),(target_report,target,current)):
        verified=export_bindings(report,files,expected.keys())
        for key,path in expected.items():
            if verified[key]!=[path]:
                raise ValueError('Command module differs from its verified native stream key: '+key)
    retired=previous.keys()-current.keys()
    introduced=current.keys()-previous.keys()
    if retired.difference(changes['removed']) or introduced.difference(changes['added']):
        raise ValueError('Reused command module path differs from the native stream inventory')


def compile_command_module_moves(compiler,request,source,source_files,working,candidate,platform,modules):
    stage=compiler.work/'without-renamed-command-modules'
    departures=modules.bindings(target=False)
    omitted=set(departures.values())
    write_selected(stage,source_files,source_files.keys()-omitted)
    intermediate=compiler.work/'without-renamed-command-modules.cfe'
    compiler.compile_extension(stage,intermediate,platform)
    delta=extension_image.delta(extension_image.read(source),extension_image.read(intermediate))
    if delta['added'] or delta['changed'] or set(delta['removed'])!=departures.keys():
        raise ValueError('Temporary CFE changed more than the renamed command module streams')
    options=dict(request['compiler'],base_cf=str(intermediate))
    with ibcmd_backend.Compiler(dict(request,compiler=options)) as second:
        compile_extension_with_resources(second,working,candidate,platform)


def compile_command_moves_with_root_edits(compiler,request,source,before,source_files,source_report,target,
                                         candidate,platform,modules,*,storage_format):
    root=before.manifest.root_id
    previous,current=(verify_xml_root(files,root) for files in (source_files,target))
    edits=extension_properties.root_scalar_edits(previous,current)
    if not edits:
        return False
    raw=source_files['Configuration.xml']
    for field,(_,value) in edits.items():
        tag=field.encode('ascii')
        replacement=(b'<'+tag+b'>'+escape(value).encode('utf-8')+b'</'+tag+b'>') if value else b'<'+tag+b'/>'
        raw,count=re.subn(rb'<'+tag+rb'(?:/>|>[^<]*</'+tag+rb'>)',lambda _:replacement,raw)
        if count!=1:
            raise ValueError('Cannot isolate the compiled extension root property: '+field)

    directory=compiler.work/'root-edits-for-command-moves'
    write_selected(directory,source_files,source_files.keys()-{'Configuration.xml'})
    (directory/'Configuration.xml').write_bytes(raw)
    staged=extension_files(directory)
    if extension_properties.root_scalar_edits(previous,verify_xml_root(staged,root))!=edits:
        raise ValueError('Isolated extension root XML differs from its reviewed properties')
    projected=compiler.work/'root-edits-for-command-moves.cfe'
    if not compile_assignment_fallback(compiler,source,before,source_files,source_report,staged,projected,platform,
                                       storage_format=storage_format):
        return False
    delta=extension_image.delta(before,extension_image.read(projected),storage_format=storage_format)
    if delta!=dict(added=[],removed=[],changed=[root]):
        raise ValueError('Isolated extension root edits changed other native records')
    projected_request=dict(request,compiler=dict(request['compiler'],base_cf=str(projected)))
    with ibcmd_backend.Compiler(projected_request) as second:
        compile_command_module_moves(second,projected_request,projected,staged,target.base,candidate,platform,modules)
    return True


def assignment_input(path):
    return (path=='Configuration.xml' or path.count('/')==1 and path.endswith('.xml') and
            path.startswith(('Languages/','DocumentNumerators/','Documents/','Reports/','ExternalDataSources/','PaletteColors/','Subsystems/')))


ASSIGNMENT_FALLBACK_FIELDS={
    **{kind:(field,) for kind,(field,_) in extension_assignments.FIELDS.items()},
    'Report':tuple(field for field,kind in extension_property_states.REFERENCE_TARGETS['Report'].items() if kind=='Template'),
}


def compile_assignment_fallback(compiler,source,before,source_files,source_report,target,candidate,platform,*,storage_format=None):
    changed={path for path in source_files.keys()|target.keys() if assignment_input(path)
             and not configuration_export.file_equal(path,source_files,target)}
    if not changed:
        return False
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2]
             for files in (source_files,target))
    targets=extension_assignments.TARGET_KINDS|extension_image.ROOT_COLLECTION_FEATURES.keys()|{'ExternalDataSource'}
    changed_targets=any(record['kind'] in targets and record['path'] in changed
                        for inventory in (old,new) for record in inventory.values())
    changed_assignments=any(extension_assignments.declared(record,field=field)!=(
                                extension_assignments.declared(old[oid],field=field) if oid in old else '')
                            for oid,record in new.items() if record['path'] in changed
                            for field in ASSIGNMENT_FALLBACK_FIELDS.get(record['kind'],()))
    root=before.manifest.root_id
    reordered='Configuration.xml' in changed and extension_lifecycle.stored_permutations(old,new,root)
    root_edits=extension_properties.root_scalar_edits(old[root]['node'],new[root]['node'])
    adopted=any(record['kind'] in {'Subsystem','Document'} and record['path'] in changed
                and not extension_lifecycle.is_own(record) for record in new.values())
    if not (reordered or changed_targets or changed_assignments or root_edits or adopted):
        return False
    # Rebuilding an adopted document can reset the native unchecked Type pattern.
    if any(row['path'] in changed and oid in old and old[oid]['path']==row['path']
           and extension_scoped_records.member_type_edits(source_files,target,row) for oid,row in new.items()):
        return False
    projected,functions=extension_external_functions.project(target,new)
    subsystems=extension_scoped_records.project_new_subsystems(projected,old,new,platform) if adopted else {}
    if subsystems:
        projected=projected.select(projected.keys())
        projected.update(dict(subsystems.values()))
    stage=compiler.work/'assignments-xml'
    extension_scoped_records.stage_whole_export(stage,source_files,projected)
    rebuilt=compiler.work/'assignments.cfe'
    try:
        if adopted:
            compiler.bootstrap_extension(stage,rebuilt,platform,source_cfe=source)
        else:
            compiler.bootstrap_extension(stage,rebuilt,platform)
    except ibcmd_backend.CompilationRejected:
        return False
    rebuilt_image=extension_image.read(rebuilt)
    if subsystems:
        restored=compiler.work/'adopted-subsystems.cfe'
        rebuilt_image=extension_scoped_records.restore_new_subsystems(rebuilt,rebuilt_image,restored,subsystems,new)
        rebuilt=restored
    if functions:
        rebuilt,rebuilt_image=extension_external_functions.install(
            compiler,platform,source,before,rebuilt,rebuilt_image,new,functions)
    features=before.target_features(rebuilt_image)
    if features!=rebuilt_image.manifest.required_features:
        native_cfe=compiler.work/'assignments-native-header.cfe'
        rebuilt_image=extension_image.write_required_features(rebuilt,native_cfe,features)
        rebuilt=native_cfe
    actual,report=reverse_export(compiler,rebuilt,platform,compiler.work/'assignments-export')
    verify_export(actual,target)
    changed_records=set(extension_image.delta(before,rebuilt_image,storage_format=storage_format)['changed'])-{root}
    previous=export_bindings(source_report,source_files,changed_records,source=source,image=before)
    current=export_bindings(report,actual,changed_records,source=rebuilt,image=rebuilt_image)
    preserved={key for key,paths in previous.items() if paths and paths==current[key]
               and all(configuration_export.file_equal(path,source_files,target) for path in paths)}
    with extension_image.open_records(source,before) as original, extension_image.open_records(rebuilt,rebuilt_image) as compiled:
        root_body=extension_assignments.preserve_root(original[root],compiled[root],old,new,original,compiled,root,platform)
    extension_image.restore_packed(source,before,rebuilt,rebuilt_image,preserved,candidate,root_body=root_body,
                                   storage_format=storage_format)
    return True


CREATION_FALLBACK_KINDS={
    'CommonAttributes':'CommonAttribute',
    'EventSubscriptions':'EventSubscription',
    'FunctionalOptions':'FunctionalOption',
    'FunctionalOptionsParameters':'FunctionalOptionsParameter',
    'ScheduledJobs':'ScheduledJob',
    'SessionParameters':'SessionParameter',
    'WSReferences':'WSReference',
}


def recompiled_declaration_path(path):
    return (path.partition('/')[0] in CREATION_FALLBACK_KINDS
            and path.count('/')==1 and path.endswith('.xml'))


def compile_as_creations(compiler, compiler_request, source_files, target, working, candidate, platform, *, storage_format=None):
    """Make ibcmd-rs compile selected existing objects through its creation path."""
    assets={name.partition('/Ext/Template/')[0]+'/Ext/Template.xml' for name in source_files.keys()|target.keys()
            if '/Ext/Template/' in name and not configuration_export.file_equal(name,source_files,target)}
    originals={}
    for path in assets:
        original=compound_resource_definition(source_files,path)
        edited=compound_resource_definition(target,path)
        if (original and edited and original['node'].get('uuid')==edited['node'].get('uuid')
                and original['template_type']==edited['template_type']):
            originals[original['node'].get('uuid')]=original
    declarations={path for path in source_files.keys()&target.keys()
                  if recompiled_declaration_path(path) and not configuration_export.file_equal(path,source_files,target)}
    template_declarations={path for path in source_files.keys()&target.keys()
                           if path.endswith('.xml') and '/Ext/' not in path and native_streams.template_files((path,))
                           and not configuration_export.file_equal(path,source_files,target)}
    if not (originals or declarations or template_declarations):
        return False
    _,_,inventory,_=configuration_export.inventory(source_files.base,file_backed=True,files=source_files)
    retained=set()
    if declarations or template_declarations:
        _,_,after,root=configuration_export.inventory(target.base,file_backed=True,files=target)
        q=configuration_export.Q
        for oid,record in inventory.items():
            path,kind=record['path'],record['kind']
            edited=after.get(oid)
            if path in template_declarations and kind in ('CommonTemplate','Template') and edited is not None:
                types={row['node'].findtext(q+'Properties/'+q+'TemplateType') for row in (record,edited)}
                if (len(types)==2 and types<=extension_resource_relations.TEMPLATE_TYPES
                        and all(edited[field]==record[field] for field in ('path','kind','name','parent_id'))
                        and all(extension_lifecycle.is_own(row) for row in (record,edited))):
                    originals[oid]=record
            if (path not in declarations or kind!=CREATION_FALLBACK_KINDS[path.partition('/')[0]] or edited is None
                    or edited['kind']!=kind or edited['name']!=record['name']):
                continue
            owned_files=set(record['files'])|set(edited['files'])
            routes=object_resources.routes({oid:record},codecs={'Deferred','WSDefinition'},standalone=True)
            resources={key:{name for name in owned_files if object_resources.matches(route,name)}
                       for key,route in routes.items()}
            allowed={path}.union(*resources.values())
            if (any(row['path']!=path or row['parent_id']!=root['id'] or not set(row['files'])<=allowed
                           or row['node'].findtext(q+'Properties/'+q+'ObjectBelonging') not in (None,'Own')
                           for row in (record,edited))):
                continue
            originals[oid]=record
            retained.update(key for key,paths in resources.items() if paths and all(
                configuration_export.file_equal(name,source_files,target) for name in paths))
    if not originals:
        return False
    omitted=set()
    updates={}
    for oid,record in sorted(originals.items()):
        kind=record['kind']
        parent=inventory[inventory[oid]['parent_id']]['path']
        name=inventory[oid]['name']
        registration=f'<{kind}>{name}</{kind}>'.encode()
        raw,count=re.subn(rb'(?m)^\t\t\t'+re.escape(registration)+rb'\r?\n',b'',
                          updates.get(parent,source_files[parent]),count=1)
        if count!=1:
            raise ValueError('Object is missing from its CFE owner declaration: '+name)
        updates[parent]=raw.replace(b'<ChildObjects>\r\n\t\t</ChildObjects>',b'<ChildObjects/>',1)
        omitted.update(record['files'] if recompiled_declaration_path(record['path']) else (record['path'],))
        if kind in ('CommonTemplate','Template'):
            route=object_resources.routes({oid:record},codecs={'Template'})[oid+'.0']
            omitted.update(path for path in source_files if object_resources.matches(route,path))
    stage=compiler.work/'without-recompiled-objects'
    for name in source_files.keys()-omitted:
        path=stage/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(updates[name] if name in updates else source_files[name])
    intermediate=compiler.work/'without-recompiled-objects.cfe'
    compiler.compile_extension(stage,intermediate,platform)
    options=dict(compiler_request['compiler'],base_cf=str(intermediate))
    with ibcmd_backend.Compiler(dict(compiler_request,compiler=options)) as second:
        compile_extension_with_resources(second,working,candidate,platform)
    before,after=map(extension_image.read,(compiler.base,candidate))
    if not retained<=before.records.keys() & after.records.keys():
        raise ValueError('Recompiled extension lost an unchanged resource')
    changed={key for key in retained if before.records[key]!=after.records[key]}
    root=before.manifest.root_id
    root_body=None
    if root==after.manifest.root_id and before.records[root]!=after.records[root]:
        with extension_image.open_records(compiler.base,before) as original, extension_image.open_records(candidate,after) as compiled:
            source_root=original[root]
            if source_root==compiled[root]:
                root_body=source_root
    if changed or root_body is not None:
        restored=candidate.with_name('recompiled-with-original-resources.cfe')
        extension_image.restore_packed(compiler.base,before,candidate,after,changed,restored,
                                       root_body=root_body,storage_format=storage_format)
        os.replace(restored,candidate)
    return True


def unchanged_forms(changed,binding,original,expected,actual,original_report,candidate_report):
    """Only restore existing managed form streams with the same full file bindings."""
    managed={}
    for key in changed:
        identity,separator,suffix=key.partition('.')
        if not separator:
            continue
        owner=binding.records[key]
        kind=metadata_identifiers.class_labels().get(owner['class_id'])
        if identity==owner['object_id'] and kind and kind.endswith('Form'):
            route=native_streams.routes(kind).get('.'+suffix,{})
            if route.get('codec')=='ManagedForm':
                managed[key]=kind
    if not managed:
        return set()
    source_bindings=export_bindings(original_report,original,managed.keys())
    target_bindings=export_bindings(candidate_report,actual,managed.keys())
    claims=[]
    for report in (original_report,candidate_report):
        claims.append(Counter(path.replace('\\','/') for row in report['export']['storage']['entries']
                              for path in row['outputs']))
    restored=set()
    for key,kind in managed.items():
        paths=source_bindings[key]
        layout=[path for path in paths if path.endswith('/Ext/Form.xml')]
        if (len(layout)!=1 or paths!=target_bindings[key]
                or any(counts[path]!=1 for counts in claims for path in paths)):
            continue
        declaration=layout[0].removesuffix('/Ext/Form.xml')+'.xml'
        if (declaration not in original or declaration not in expected
                or any(not configuration_export.file_equal(path,original,expected) for path in (*paths,declaration))):
            continue
        extension_properties.declaration(original[declaration],binding.records[key]['object_id'],kind,None)
        restored.add(key)
    return restored


def unchanged_projected_streams(source,before,candidate,after,changed,report,comparison,expected,original_files):
    from crs_tools.changes.value_name_projection import PREDEFINED_PATH

    projected={path for path in comparison if configuration_export.file_equal(path,comparison,expected)}
    if not projected:
        return set()
    keys,accounts=set(),set()
    for row in report['export']['storage']['entries']:
        key=row['logical_key']
        outputs=[name.replace('\\','/') for name in row['outputs']]
        if key not in changed or '.' not in key or not projected.intersection(outputs):
            continue
        keys.add(key)
        if (len(outputs)==1 and key.endswith(zero_accounts.SUFFIX) and outputs[0].startswith(zero_accounts.FOLDER+'/')
                and outputs[0].endswith(PREDEFINED_PATH)):
            declaration=outputs[0].removesuffix(PREDEFINED_PATH)+'.xml'
            if configuration_export.file_equal(declaration,original_files,expected):
                # Recompiling the account changes native rowset layout. A name-only
                # projection can use the original stream and verify the combined CFE.
                accounts.add(key)
    if not keys:
        return set()
    with extension_image.open_records(source,before) as original, extension_image.open_records(candidate,after) as compiled:
        return accounts|{key for key in keys-accounts if original[key]==compiled[key]}


def verify_xml_root(files,root_id):
    raw=files.get('Configuration.xml')
    if raw is None or any(marker in raw.upper() for marker in (b'<!DOCTYPE',b'<!ENTITY')):
        raise ValueError('CFE preparation requires a safe Configuration.xml')
    try:
        return export_coverage.declaration_node(ElementTree.fromstring(raw),root_id,'Configuration')
    except ValueError:
        raise ValueError('CFE root differs from Configuration.xml') from None


def verify_platform_index_resources(files, registrations, platform):
    q = configuration_export.Q
    for row in registrations:
        if not row.tag.startswith(q) or not row.text:
            continue
        kind, name = row.tag.removeprefix(q), row.text.strip()
        owner = f'{metadata_structure.folder(kind)}/{name}'
        path = f'{owner}/Ext/AdditionalIndexes.xml'
        if path in files and not object_resources.empty_file(dict(path=path, codec='AdditionalIndexes'), files[path]):
            raise ValueError(f'CFE platform {platform} does not support AdditionalIndexes for {kind}.{name}')
        path = f'{owner}/Ext/Aggregates.xml'
        if kind != 'AccumulationRegister' or path not in files:
            continue
        declaration = files.get(owner+'.xml')
        node = ElementTree.fromstring(declaration).find(q+kind) if declaration is not None else None
        if (node is not None and extension_lifecycle.is_own(dict(node=node))
                and not object_resources.empty_file(dict(path=path, codec='Aggregates'), files[path])):
            raise ValueError(f'CFE platform {platform} does not support Aggregates for own {kind}.{name}')


def verify_platform_objects(files, root, platform, compatibility):
    version=platform_profiles.version_parts(platform)[:3]
    q=configuration_export.Q
    registrations=root.findall(q+'ChildObjects/*')
    if version<=(8,5,4):
        verify_platform_index_resources(files,registrations,platform)
    classes={node.tag for node in registrations}
    platform_minimum=CFE_OBJECT_MINIMUM | OWN_OBJECT_MINIMUM
    restricted={kind:minimum for kind,minimum in platform_minimum.items()
                if version<minimum and q+kind in classes}
    incompatible={kind:minimum for kind,minimum in OWN_OBJECT_COMPATIBILITY.items()
                  if compatibility<minimum and q+kind in classes}
    restrict_subsystems=version<(8,3,25) and q+'Subsystem' in classes
    if not (restricted or incompatible or restrict_subsystems):
        return
    _,_,inventory,_=configuration_export.inventory(files.base,file_backed=True,files=files)
    for row in inventory.values():
        kind=row['kind']
        own=extension_lifecycle.is_own(row)
        if (restrict_subsystems and kind=='Subsystem' and own and row['parent_id'] in inventory
                and not extension_lifecycle.is_own(inventory[row['parent_id']])):
            raise ValueError('Own child of an adopted subsystem requires platform 8.3.25 or newer')
        if kind in restricted and (own or kind in CFE_OBJECT_MINIMUM):
            minimum='.'.join(map(str,restricted[kind]))
            belonging='own' if own else 'adopted'
            raise ValueError(f'CFE {belonging} object {kind}.{row["name"]} requires platform {minimum} or newer: {platform}')
        if own and kind in incompatible:
            minimum=incompatible[kind]
            raise ValueError(f'CFE own object {kind}.{row["name"]} requires extension compatibility '
                             f'{minimum//10000}.{minimum//100%100}.{minimum%100} or newer')


def preserved_report_layouts(source,before,candidate,after,changed,files,report,*,overlays=None,expected=None):
    overlays=overlays or {}
    changed_bodies={key for key in set(changed)|overlays.keys() if '.' not in key}
    if not changed_bodies:
        return {}
    definitions={}
    for key,paths in export_bindings(report,files,changed_bodies).items():
        reports=[path for path in paths if path.startswith('Reports/') and path.count('/')==1 and path.endswith('.xml')]
        if reports:
            definitions[key],=reports
    replacements={}
    if definitions:
        with extension_image.open_records(source,before) as original, extension_image.open_records(candidate,after) as compiled:
            for oid,path in definitions.items():
                raw=overlays[oid] if oid in overlays else compiled[oid]
                definition=(expected if oid in overlays else files)[path]
                body=extension_properties.preserve_report_layout(original[oid],raw,definition,oid)
                if body is not None:
                    replacements[oid]=body
    return replacements


def adopted_registration_updates(source,before,candidate,after,changes,files,platform,*,compiled,original_export,
                                 main_cf=None):
    added=set(changes['added'])
    touched=added|set(changes['changed'])
    if not touched:
        return {}
    q=configuration_export.Q
    registers=extension_properties.REGISTER_FIELD_OWNERS if compiled and platform_profiles.legacy(platform) else set()
    state_owners=extension_property_states.FORM_OWNER_ADOPTION_KINDS|registers|{'Subsystem'}
    folders={metadata_structure.folder(kind):kind for kind in state_owners}
    owners={}
    for path in files:
        kind=folders.get(path.partition('/')[0])
        scope=touched if kind=='Subsystem' or kind in registers else added
        if not scope or kind is None or path.count('/')!=1 or not path.endswith('.xml'):
            continue
        root=ElementTree.fromstring(files[path])
        node=root.find(q+kind)
        if node is not None and node.get('uuid') in scope and node.findtext(
                q+'Properties/'+q+'ObjectBelonging')=='Adopted':
            owners[node.get('uuid')]=kind,node,path
    if not owners:
        return {}
    updates={}
    previous_files=None
    with extension_image.open_records(source,before) as original, extension_image.open_records(candidate,after) as records:
        for key,(kind,node,path) in owners.items():
            if kind in registers:
                if key in added:
                    normalized=extension_property_states.new_register_adoption_defaults(records[key],key,kind,node,platform)
                else:
                    if previous_files is None:
                        previous_files=original_export()
                    if path not in previous_files:
                        continue
                    normalized=extension_properties.retained_register_adoption(
                        original[key],records[key],previous_files[path],files[path],key,kind,node,platform)
                if normalized is not None:
                    updates[key]=normalized
                continue
            if kind!='Subsystem':
                base=node.findtext(q+'Properties/'+q+'ExtendedConfigurationObject')
                normalized=extension_property_states.new_form_owner_state(records[key],key,base,kind,compiled=compiled,
                                                                          main_cf=main_cf,platform=platform)
                if normalized is not None:
                    updates[key]=normalized
                continue
            previous=original[key] if key in original else None
            _,state,_,observed,expected=extension_property_states.subsystem_collection_state(
                previous,records[key],key,compiled=compiled)
            defaults_changed=(compiled and previous is None
                              and extension_properties.set_new_subsystem_defaults(state[0],node,platform))
            overrides=({extension_property_states.SUBSYSTEM_COLLECTION_STATE: expected} if observed!=expected else {})
            if defaults_changed or overrides:
                updates[key]=extension_property_states.write_states(*state[:2],overrides)
    return updates


def recovery_reference_keys(opaque,original,expected,before,after):
    from crs_tools.changes.extension_body_relations import BODY_RELATION_KINDS

    selected=set()
    for oid in opaque:
        old,new=before.get(oid),after.get(oid)
        if (old is not None and new is not None and old['kind'] in BODY_RELATION_KINDS
                and all(old[key]==new[key] for key in ('kind','name','path','parent_id'))
                and all(extension_lifecycle.is_own(row) for row in (old,new))
                and configuration_export.file_equal(old['path'],original,expected)):
            selected.add(oid)
    return selected


def retained_selector_proofs(source,image,original,requested,expected,old,new,different,unreadable):
    from crs_tools.changes import command_name_projection
    from crs_tools.changes.resource_retargets import resource_retarget_proof

    if not unreadable and not any(path.endswith(('/Ext/Rights.xml','/Ext/CommandInterface.xml','/Ext/Form.xml')) for path in different):
        return {}
    names=role_name_projection.reused_inline_names(old,new,old.keys() & new.keys())
    if not names:
        return {}
    codecs={'Rights','CommandInterface','ManagedForm'}
    previous=object_resources.routes(old,codecs=codecs)
    proofs={}
    with extension_image.open_records(source,image) as records:
        for key,route in object_resources.routes(new,codecs=codecs).items():
            path,owner=route['path'],route['owner_id']
            if key not in unreadable and path not in different:
                continue
            if route['codec']=='CommandInterface' and not extension_resource_relations.is_owned_command_interface(path):
                continue
            if (key not in records or previous.get(key)!=route or path not in expected
                    or not all(extension_lifecycle.is_own(side[owner]) for side in (old,new))
                    or not all(configuration_export.file_equal(path,original,side) for side in (requested,expected))):
                continue
            if route['codec']=='ManagedForm':
                pairs,edits=command_name_projection.form_command_substitutions(path,expected[path],records[key],names)
                if pairs:
                    proofs[key]=dict(path=path,command_edits=edits)
                continue
            proof=resource_retarget_proof(native_streams.route_role(route),path,expected[path],names,lambda:records[key])
            if proof:
                proofs[key]=proof
    return proofs


def recover_substituted_records(compiler,origin,expected,platform,*,actual=None,opaque=(),failed=(),requested=None):
    source,image,original,replacements=origin
    requested=expected if requested is None else requested
    different=None
    if actual is not None:
        if expected.keys()!=actual.keys():
            return {},{}
        different={path for path in expected if not configuration_export.file_equal(path,expected,actual)}
        if not different:
            return {},{}
    if not different and not (opaque or failed):
        return {},{}
    if original is None:
        original,_=reverse_export(compiler,source,platform,compiler.work/'enum-prior-export')
    old,new=(configuration_export.inventory(files.base,file_backed=True,files=files)[2]
             for files in (original,expected))
    redirects=extension_body_relations.value_redirects(source,image,original,expected,old,new)
    selectors=retained_selector_proofs(source,image,original,requested,expected,old,new,
                                       different or set(),set(opaque)|set(failed))
    if not redirects and not replacements and not selectors:
        return {},{}
    routes={row['path']:(key,row['codec']) for key,row in
            object_resources.routes(new,codecs={'ManagedForm','Flowchart'}).items()} if redirects else {}
    if redirects:
        routes.update((row['path'],(oid,None)) for oid,row in new.items() if row['kind'] in extension_properties.DATA_XML_OWNERS
                      and extension_lifecycle.is_own(row))
    affected={}
    created={}
    replacement_ids=set(replacements.values())
    selected={proof['path'] for proof in selectors.values()}
    for path,(key,codec) in sorted(routes.items()):
        retained=key in image.records
        if retained:
            if not configuration_export.file_equal(path,original,requested):
                continue
        elif key not in replacement_ids or different is not None and path not in different:
            continue
        xml=expected[path].decode('utf-8-sig')
        refs=metadata_references.required(xml)&redirects.keys() if any(ref in xml for ref in redirects) else set()
        if refs:
            values=dict(redirects[ref] for ref in refs)
            if None in values.values():
                raise ValueError('Retained XML references retired predefined values: '+path)
            if retained:
                affected[key]=xml,values,codec
            else:
                created[key]=values
            selected.add(path)
    for key,proof in selectors.items():
        if 'command_edits' in proof and key not in affected:
            affected[key]=expected[proof['path']].decode('utf-8-sig'),{},'ManagedForm'
    references=recovery_reference_keys(opaque,original,requested,old,new)-affected.keys() if replacements else set()
    recoverable=affected.keys()|references|created.keys()|selectors.keys()
    if (not set(opaque)<=recoverable or not set(failed)<=(affected.keys()|selectors.keys())
            or different is not None and not different<=selected):
        return {},{}
    from crs_tools.metadata.compiled_graph import TypeIndex
    from crs_tools.changes import metadata_type_references
    from crs_tools.formats import native_metadata as native

    prefix='unexportable-substitutions' if opaque or failed else 'mismatched-substitutions'
    with extension_scoped_records.open_bootstrapped_records(compiler,original,expected,platform,prefix) as rebuilt, \
            extension_image.open_records(source,image) as original_records:
        indexes=(TypeIndex(old,original_records,platform,include_extension=True),
                 TypeIndex(new,rebuilt,platform,include_extension=True)) if affected and replacements else ()
        restored={}
        for key,proof in selectors.items():
            if key not in rebuilt:
                raise ValueError('Recompiled extension selector stream is absent: '+key)
            if key in affected:
                continue
            restored[key]=rebuilt[key]
            extension_resource_relations.verify_reference_substitution(
                proof['role'],key,original_records[key],restored[key],proof['references'])
        for key,(xml,values,codec) in affected.items():
            types={}
            if indexes:
                names=metadata_type_references.required(xml,indexes[0])
                types=metadata_type_references.replacement_types(names,*indexes,replacements)
            restored[key]=rebuilt[key]
            command_edits=selectors.get(key,{}).get('command_edits',())
            module=None
            if command_edits:
                companion=selectors[key]['path'][:-4]+'/Module.bsl'
                if companion in expected and not configuration_export.file_equal(companion,original,expected):
                    module=companion,expected[companion]
            metadata_references.verify_native_substitutions(original_records[key],restored[key],values,
                form=codec=='ManagedForm',types=types,command_edits=command_edits,module=module)
        recompiled={key:rebuilt[key] for key in references}
        for key,values in created.items():
            body=rebuilt[key]
            observed=set(metadata_references.native_value_pairs(native.Parser(body.decode('utf-8-sig')).documents()))
            target={(kind,value) for (kind,_),value in values.items()}
            if not target<=observed or values.keys()&observed:
                raise ValueError('Replacement declaration defaults differ from the verified target: '+key)
            recompiled[key]=body
        return restored,recompiled


def verify_compatibility_fields(path,image,platform,mode):
    from crs_tools.formats import native_metadata

    root=image.manifest.root_id
    with extension_image.open_records(path,image) as records:
        documents=native_metadata.Parser(records[root].decode('utf-8-sig')).documents()
    extension_properties.root_scalar_atoms(documents,root,platform,extension_properties.COMPATIBILITY_MODE,mode)


@dataclass(frozen=True)
class PreparationInputs:
    """One CFE and XML selection for all resource passes of this compilation."""
    source: Path
    before: extension_image.Image
    base_digest: str
    binding: Optional[extension_repository_base.RepositoryBase]
    working: Path
    target_digest: str

    def check_source(self, stage):
        if limits.file_digest(self.source) != self.base_digest or extension_image.stamp(self.source.stat()) != self.before.stamp:
            raise ValueError('Source CFE changed during ' + stage)

    def checked_target(self, stage):
        files = extension_files(self.working)
        if configuration_export.fingerprint(files) != self.target_digest:
            raise ValueError('Extension XML changed during ' + stage)
        return files


def compile_identity_projection(request, inputs, candidate, original, original_report, staged,
                                renames, replacements, displaced, *, rename_projection, compiler, target):
    from crs_tools.exports.configuration_inventory import projection_proofs

    source, before, binding = inputs.source, inputs.before, inputs.binding

    inner_request = {key:value for key,value in request.items() if key!='base_version_storage'}
    projected_xml=staged.with_suffix('')
    pictures,types,values,comparison=extension_identity_projection.project_names(
        source,before,original,target,renames,request['platform'])
    replacement_origin=(source,before,original,{old:value[0] for old,value in replacements.items()}) if replacements else None
    result,image,_ = compile_verified(inner_request,staged,inputs.working,candidate,
                                      original_xml=projected_xml,inside_identity_projection=True,
                                      replacement_origin=replacement_origin,projected_names=pictures|types|values)
    if result['target_fingerprint']!=inputs.target_digest:
        raise ValueError('Extension XML changed during identity projection')
    if pictures:
        result['projected_picture_files']=projection_proofs(pictures)
    if types:
        result['projected_type_name_files']=projection_proofs(types)
    if values:
        result['projected_value_name_files']=projection_proofs(values)
    if comparison:
        result['projected_value_comparison_files']=projection_proofs(comparison)
    if rename_projection is not None and rename_projection!=staged and rename_projection.is_file():
        reverse_export(compiler,rename_projection,request['platform'],rename_projection.with_suffix(''))
    inputs.check_source('identity projection')
    delta = extension_image.delta(before,image,storage_format=result['storage_format'])
    if not renames.keys()<=set(delta['changed']):
        raise ValueError('Compiled CFE lost a declaration rename')
    if displaced:
        if not displaced.keys()<=set(delta['removed']):
            raise ValueError('Compiled CFE retained a displaced object')
        result['displaced_declarations']=displaced
    if not replacements.keys()<=set(delta['removed']) or not {oid for oid,_ in replacements.values()}<=set(delta['added']):
        raise ValueError('Compiled CFE lost a replaced declaration identity')
    result['record_outputs'].update({oid:[row['path']] for oid,row in renames.items()})
    removed_outputs=export_bindings(original_report,original,set(delta['removed']),source=source,image=before)
    result['record_outputs'].update(removed_outputs)
    if replacements:
        def bindings(records):
            for key in records:
                for path in result['record_outputs'].get(key,()):
                    yield key.partition('.')[0],path
        replaced=configuration_export.replaced_object_paths(
            replacements,{oid for oid,_ in replacements.values()},bindings(delta['removed']),bindings(delta['added']))
        if replaced:
            result['replaced_paths']=sorted(replaced.union(result.get('replaced_paths',())))
    record_verified_resources(result,compound_resources(removed_outputs,original))
    result.update(base_sha256=inputs.base_digest,native_records=delta)
    forms={oid:row for oid,row in renames.items() if row['kind'] in extension_lifecycle.FORMS}
    owners={oid:row for oid,row in renames.items() if oid not in forms}
    if forms:
        result['renamed_forms']=forms
    if owners:
        result['renamed_declarations']=owners
    for old,(oid,kind) in replacements.items():
        field='replaced_forms' if kind in extension_lifecycle.FORMS else 'replaced_declarations'
        result.setdefault(field,{})[old]=oid
    if binding is not None:
        result['repository_base'] = binding.report(delta)
    return result,image,binding


def stage_native_target(compiler, donor, source, before, target, original, original_report,
                        candidate, platform, *, storage_format=None):
    """Keep the original packed records of paths that did not change in the reviewed XML."""
    shutil.copyfile(donor,candidate)
    supplied=extension_image.read(candidate)
    changes=extension_image.delta(before,supplied,storage_format=storage_format)
    actual,report=reverse_export(compiler,candidate,platform,compiler.work/'native-target-export')
    verify_export(actual,target)
    _,_,new,_=configuration_export.inventory(actual.base,file_backed=True,files=actual)
    edited={path for path in original.keys()|actual.keys()
            if not configuration_export.file_equal(path,original,actual)}
    resource_owners=set()
    for selected,files,index,path,image in ((changes['added'],actual,report,candidate,supplied),
                                             (changes['removed'],original,original_report,source,before)):
        bindings=export_bindings(index,files,set(selected),source=path,image=image)
        for key,paths in bindings.items():
            if edited.isdisjoint(paths):
                raise ValueError('Native CFE record inventory change has no edited XML or BSL file: '+key)
        resource_owners.update(row['id'] for row in compound_resources(bindings,files).values() if row['codec']=='RawBinary')
    bindings=export_bindings(report,actual,set(changes['changed']),source=candidate,image=supplied)
    restored={key for key,paths in bindings.items() if key not in resource_owners and edited.isdisjoint(paths)}
    if restored:
        previous_bindings=export_bindings(original_report,original,restored,source=source,image=before)
        restored={key for key in restored if edited.isdisjoint(previous_bindings[key])}
    root=before.manifest.root_id
    root_body=None
    replacements={}
    tasks=[key for key in bindings.keys()-restored if key in new and new[key]['kind']=='Task']
    if root in bindings or tasks:
        with extension_image.open_records(source,before) as records, extension_image.open_records(candidate,supplied) as compiled:
            if root in restored:
                root_body=records[root]
            if tasks or root in bindings and root not in restored:
                _,_,old,_=configuration_export.inventory(original.base,file_backed=True,files=original)
                if root in bindings and root not in restored:
                    root_body=extension_assignments.preserve_root(
                        records[root],compiled[root],old,new,records,compiled,root,platform)
            for key in tasks:
                body=extension_property_states.preserve_own_task_assignment_context(
                    old.get(key),new[key],old,new,records,compiled)
                if body is not None:
                    replacements[key]=body
    if restored or root_body is not None or replacements:
        replacement=candidate.with_name('native-target-restored.cfe')
        extension_image.restore_packed(source,before,candidate,supplied,restored-{root},replacement,
                                       root_body=root_body,storage_format=storage_format,replacements=replacements)
        os.replace(replacement,candidate)
        return restored,None
    return restored,(actual,report)


def compile_with_projected_properties(compiler,source,before,original,report,staged,candidate,platform,*,
                                      xdto_projections,storage_format=None):
    """Project controls for compilation and reinstall verified native states."""
    updates={}
    replacements={}
    retained_streams=set()
    original_view=original.select(original.keys())
    target_view=staged.select(staged.keys())
    for path,declaration,_ in xdto_projections.values():
        target_view[path]=declaration
    with extension_image.open_records(source,before) as records:
        grouped,table_bodies=extension_grouped_properties.compile_presentations(
            compiler,platform,before,records,original,staged,report.get('recovered_grouped_properties',{}))
        updates.update((key,proof.body) for key,proof in grouped.items())
        replacements.update(table_bodies)
        for row in report['export']['storage']['entries']:
            outputs=row['outputs']
            if len(outputs)!=1:
                continue
            path,=outputs
            if not (path.endswith('.xml') and path in original and path in staged
                    and configuration_export.file_equal(path,original,staged)):
                continue
            raw=original[path]
            if b'<ObjectBelonging>Adopted</ObjectBelonging>' not in raw:
                continue
            key=row['logical_key']
            if path.startswith('CommonAttributes/') and b'<DataSeparation>' in raw:
                proof=extension_adopted_type.projection(key,path,records[key])
                if proof is None:
                    raise ValueError('Adopted common attribute export has no native DataSeparation control: '+path)
                body,_,binding,control=proof
                declaration=extension_adopted_type.project_separation_xml(raw,key,path,binding,control)
            elif path.startswith('XDTOPackages/'):
                package=path[:-4]+'/Ext/Package.bin'
                proof=extension_property_states.retained_xdto_projection(
                    key,path,records[key],raw,key+'.0' in records,package in staged)
                if proof is None:
                    continue
                body,declaration,updated=proof
                if updated is not None:
                    replacements[key]=updated
                if package in original and package in staged and configuration_export.file_equal(package,original,staged):
                    retained_streams.add(key+'.0')
            else:
                continue
            updates[key]=body
            original_view[path]=target_view[path]=declaration
    if not (updates or xdto_projections):
        return False
    with TemporaryDirectory(dir=compiler.work,prefix='projected-properties-') as temporary:
        work=Path(temporary)
        projected=work/'projected-properties.cfe' if updates else source
        base=extension_image.install_records(source,before,projected,updates) if updates else before
        if grouped:
            projected_files,report=reverse_export(compiler,projected,platform,work/'projected-source')
            for proof in grouped.values():
                original_view[proof.path]=target_view[proof.path]=projected_files[proof.path]
        directory=work/'xml'
        output=work/'compiled.cfe'
        if (grouped and original_view.keys()==target_view.keys() and all(
                configuration_export.file_equal(path,original_view,target_view) for path in target_view)):
            shutil.copyfile(projected,output)
        else:
            write_selected(directory,target_view,target_view.keys())
            request=dict(compiler=dict(backend='ibcmd',executable=str(compiler.executable),base_cf=str(projected)),
                         compiler_timeout_seconds=compiler.timeout_seconds)
            try:
                with ibcmd_backend.Compiler(request) as overlay:
                    compile_extension_with_resources(overlay,directory,output,platform,original=original_view,report=report,
                                                     source_image=base)
            except ibcmd_backend.CompilationRejected:
                return False
        image=extension_image.read(output)
        with extension_image.open_records(source,before) as saved, extension_image.open_records(output,image) as compiled:
            for key,body in updates.items():
                if key not in compiled or compiled[key]!=body:
                    raise ValueError('Compilation changed a projected retained property record: '+key)
            for key,(_,_,binding) in xdto_projections.items():
                replacements[key]=extension_property_states.restore_first_xdto_controls(compiled[key],key,*binding)
            for key in retained_streams:
                if key not in compiled or compiled[key]!=saved[key]:
                    raise ValueError('Compilation changed a retained extension resource: '+key)
        changed=extension_image.delta(before,image,storage_format=storage_format)['changed']
        restored=((updates.keys()|retained_streams)-replacements.keys())&set(changed)
        if restored or replacements:
            extension_image.restore_packed(source,before,output,image,restored,candidate,
                                           replacements=replacements,storage_format=storage_format)
        else:
            os.replace(output,candidate)
    return True


def adopted_xdto_compile_error(error):
    message=str(error)
    return (error.codes=={'load_failed'} and 'XDTOPackages/' in message and (
        message.startswith('ibcmd failed: the loaded file does not export back to the edited tree')
        or message.endswith('XDTOPackage property Namespace has no evidenced extension property identifier')))


def pack_adopted_modules(request,source,files,routes,original,work):
    from crs_tools.changes import module_commit

    updates={}
    options=dict(backend='ibcmd',executable=request['executable'],base_cf=str(source))
    with ibcmd_backend.Compiler(dict(compiler=options,
                                     compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
        for path,key in routes.items():
            raw=files[path]
            target=raw.decode('utf-8-sig')
            prior=original[key] if key in original else None
            if prior is None:
                packed=module_commit.pack_default_module(compiler,work/key,target)
            else:
                old=module_commit.source_text(prior)
                if xml_compare.file_equal(path,old.encode('utf-8'),raw):
                    updates[key]=prior
                    continue
                packed,companions=module_commit.pack_module_blob(compiler,work/key,target,original=prior)
                if companions!=module_stream.module_companions(prior):
                    raise ValueError('Compiled module changed non-text companions: '+path)
            updates[key]=native_metadata.inflate(packed.read_bytes())
    return updates


def compile_property_state_projection(request, inputs, expected, projected, source_updates, resume, *, original_xml=None):
    source, before = inputs.source, inputs.before
    declarations,states,resource_paths,standalone_modules=projected
    source_bodies,removed_streams,standalone_declarations=source_updates
    with TemporaryDirectory(prefix='cfe-property-states-') as temporary:
        work=Path(temporary)
        base=source
        if source_bodies:
            base=work/'base.cfe'
            extension_image.install_records(source,before,base,source_bodies,omitted=removed_streams)
        staged=expected.select(expected.keys()-standalone_modules.keys())
        staged.update(declarations)
        standalone_declarations=standalone_declarations|{
            path.rsplit('/',2)[0]+'.xml' for path in standalone_modules}
        if standalone_declarations:
            # Keep equivalent declarations byte-identical to the projected
            # base so ibcmd does not rebuild inherited properties.
            options=dict(backend='ibcmd',executable=request['executable'],base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options,
                                             compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
                baseline,_=reverse_export(compiler,base,request['platform'],work/'projected-source')
            for path in standalone_declarations & baseline.keys() & staged.keys():
                if configuration_export.file_equal(path,baseline,staged):
                    staged[path]=baseline[path]
        directory=work/'xml'
        write_selected(directory,staged,staged.keys())
        inner_request=dict(request,_projected_resource_paths=resource_paths)
        inner_request.pop('base_version_storage',None)
        compiled=work/'compiled.cfe'
        _,image,_=compile_verified(inner_request,base,directory,compiled)
        donor=compiled
        if states:
            donor=work/'resources.cfe'
            with extension_image.open_records(source,before) as original:
                modules=(pack_adopted_modules(request,source,expected,standalone_modules,original,work)
                         if standalone_modules else {})
                extension_property_states.install_states(compiled,image,states,donor,original=original,modules=modules)
        return resume(donor, 'adopted resource compilation', original_xml=original_xml)


def compile_verified(request, source, working, candidate, **context):
    with ExitStack() as stack:
        if 'main_cf' in request:
            from crs_tools.changes.extension_inherited_fields import MainCF

            main_cf = request['main_cf']
            if not isinstance(main_cf, MainCF):
                path = Path(main_cf).resolve()
                if path.suffix.lower() != '.cf' or not path.is_file() or working in path.parents:
                    raise ValueError('main_cf must be an existing CF outside the XML source directory')
                request = dict(request, main_cf=stack.enter_context(MainCF(path, request['platform'])))

        platform_profiles.version_parts(request['platform'])
        before = extension_image.read(source)
        base_digest = limits.file_digest(source)
        binding = (extension_repository_base.bind(before, request['base_version_storage'], source=source)
                   if 'base_version_storage' in request else None)
        requested = extension_files(working)
        inputs = PreparationInputs(source, before, base_digest, binding, working, configuration_export.fingerprint(requested))
        return _compile_bound(request, inputs, requested, candidate, **context)


def _compile_bound(request, inputs, requested, candidate, *, original_xml=None, rename_projection=None,
                   inside_identity_projection=False, replacement_origin=None, projected_names=None):
    platform = request['platform']
    source, before, working = inputs.source, inputs.before, inputs.working
    binding = inputs.binding

    def resume(donor, stage, *, original_xml=original_xml):
        # The donor changes the candidate only. Keep the original archive and XML proof.
        inputs.check_source(stage)
        current = inputs.checked_target(stage)
        return _compile_bound(dict(request, resource_cf=str(donor)), inputs, current, candidate,
                              original_xml=original_xml, rename_projection=rename_projection,
                              inside_identity_projection=inside_identity_projection,
                              replacement_origin=replacement_origin, projected_names=projected_names)

    type_order=extension_identity_projection.project_type_order(replacement_origin,requested,platform) if replacement_origin else {}
    expected=requested
    if type_order or projected_names:
        expected=requested.select(requested.keys())
        expected.update(type_order)
        expected.update(projected_names or {})
    target_root=verify_xml_root(expected,before.manifest.root_id)
    compatibility_path=configuration_export.Q+'Properties/'+configuration_export.Q+extension_properties.COMPATIBILITY_MODE
    target_mode=target_root.findtext(compatibility_path)
    requested_format=(before.manifest.storage_format if target_mode is None
                      else extension_properties.compatibility_number(target_mode))
    verify_platform_objects(expected,target_root,platform,requested_format)
    extension_property_states.verify_target(expected,request.get('_projected_resource_paths',()))
    storage_format=None
    if requested_format!=before.manifest.storage_format:
        storage_format=requested_format
        old_format=before.manifest.storage_format
        source_mode=f'Version{old_format//10000}_{old_format//100%100}_{old_format%100}'
        verify_compatibility_fields(source,before,platform,source_mode)
    options=dict(backend='ibcmd',executable=request['executable'],base_cf=str(source))
    compiler_request=dict(compiler=options,compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    donor=Path(request['resource_cf']).resolve() if 'resource_cf' in request else None
    if donor is not None and (not donor.is_file() or working in donor.parents):
        raise ValueError('resource_cf must be an existing CFE outside the XML source directory')
    main_cf=request.get('main_cf')
    xdto,xdto_projections=extension_property_states.adopted_xdto_inputs(
        expected,before.records,main_cf,donor=donor is not None)
    project_xdto=donor is None and (bool(xdto_projections) or any(
        (key+'.0' in before.records)!=(resource in expected) for key,(_,resource) in xdto.items()))
    identity_candidates=(set(),set()) if inside_identity_projection else None

    def compile_remainder(base,xml,output,*,projected_templates=()):
        inner=dict(request)
        inner.pop('base_version_storage',None)
        if projected_templates:
            inner['_projected_templates']=frozenset(projected_templates)
        return compile_verified(inner,base,xml,output)[1]

    if donor is None and '_projected_resource_paths' not in request:
        # The outer pass verifies and restores the original Template flags and assets.
        declarations=[entry for entry in extension_scoped_records.adopted_template_declarations(expected)
                      if entry[1][0].get('uuid') not in request.get('_projected_templates',())]
        introduced_templates=[entry for entry in declarations if entry[1][0].get('uuid') not in before.records]
        if introduced_templates:
            with ibcmd_backend.Compiler(compiler_request) as compiler:
                prepared=extension_scoped_records.compile_new_adopted_templates(
                    compiler,source,expected,platform,introduced_templates,compile_remainder)
                return resume(prepared, 'first template adoption')
        templates=extension_scoped_records.retained_adopted_templates(source,before,declarations) if declarations else {}
        # A retained graphical template can still use the old name of a renamed provider.
        if identity_candidates is None and any(route['template_type']=='GraphicalSchema' for route in templates.values()):
            identity_candidates=extension_identity_projection.candidates(source,before,expected)
        project_names_first=identity_candidates is not None and bool(identity_candidates[0])
        if templates and not project_names_first:
            with ibcmd_backend.Compiler(compiler_request) as compiler:
                packed=extension_scoped_records.compile_adopted_templates(
                    compiler,source,before,expected,platform,templates,reverse_export,compile_remainder)
                if packed is not None:
                    return resume(packed, 'adopted template compilation')
        if not project_names_first:
            projected=extension_property_states.target_projection(expected)
            source_updates=extension_property_states.source_projection(source,before,expected)
            if projected[0] or source_updates[0]:
                return compile_property_state_projection(request, inputs, expected, projected, source_updates,
                                                         resume, original_xml=original_xml)
    if donor is None and main_cf is not None:
        declarations=list(extension_scoped_records.new_inherited_declarations(expected,before.records))
        if declarations:
            with ibcmd_backend.Compiler(compiler_request) as compiler:
                prepared=extension_scoped_records.compile_inherited_declarations(
                    compiler,source,expected,platform,main_cf,declarations,compile_remainder,
                    compiler_factory=ibcmd_backend.Compiler)
                return resume(prepared, 'compilation of inherited declarations')
    identities,introduced=(identity_candidates if identity_candidates is not None
                           else extension_identity_projection.candidates(source,before,expected))
    configuration_version=None
    restored=set()
    native_restored=set()
    native_export=None
    scoped_records={}
    rebound_records={}
    reference_records={}
    appearance_records={}
    value_names,value_comparison={},{}
    original_files=None
    command_paths=configuration_export.CommandModulePaths()
    with ibcmd_backend.Compiler(compiler_request) as compiler:
        property_edits,property_paths=(extension_form_properties.plan(source,before,expected)
                                       if donor is None and platform_profiles.legacy(platform) else ({},set()))
        if original_xml is not None or donor is not None or project_xdto or retained_projection_context(expected,before,platform):
            original_files,original_report=reverse_export(
                compiler,source,platform,original_xml or compiler.work/'native-target-source-export')
            verify_xml_root(original_files,before.manifest.root_id)
            q=configuration_export.Q
            versions=target_root.findall(q+'Properties/'+q+'Version')
            if len(versions)>1 or versions and (len(versions[0]) or versions[0].attrib):
                raise ValueError('Invalid CFE Configuration Version property')
            configuration_version=(versions[0].text or '') if versions else ''
        if identities or introduced:
            if original_files is None:
                try:
                    original_files,original_report=reverse_export(compiler,source,platform,compiler.work/'form-source-xml')
                except ibcmd_backend.CompilationRejected:
                    if identities:
                        raise
            if original_files is not None:
                staged=compiler.work/'identity-projection.cfe'
                staged,renames,replacements,displaced=extension_identity_projection.stage(
                    source,before,original_files,expected,identities,introduced,staged,rename_projection=rename_projection)
                if renames or replacements:
                    return compile_identity_projection(request, inputs, candidate, original_files, original_report,
                                                       staged, renames, replacements, displaced, rename_projection=rename_projection,
                                                       compiler=compiler, target=expected)
        if original_files is None and any(name.endswith('/Ext/Form.xml') and b'ConditionalAppearance' in expected[name]
                                         for name in expected):
            original_files,original_report=reverse_export(compiler,source,platform,compiler.work/'appearance-source-export')
        if original_files is not None:
            command_paths=command_module_changes(original_files,expected)
        from crs_tools.changes.value_name_projection import provider_path

        if original_files is not None and any(provider_path(path) for path in expected):
            _,_,value_names,value_comparison=extension_identity_projection.project_names(
                source,before,original_files,expected,{},platform)
            if value_names:
                expected=expected.select(expected.keys())
                expected.update(value_names)
        compile_target=extension_form_properties.project(expected,property_paths) if property_paths else expected
        compile_directory=working
        if compile_target.overrides:
            compile_directory=compiler.work/'projected-compiler-input'
            write_selected(compile_directory,compile_target,compile_target.keys())
        compile_original=(extension_form_properties.project(original_files,property_paths)
                          if original_files is not None and property_paths else original_files)
        projected_forms=compile_original is not None and bool(original_report.get('recovered_form_appearance')
                                                               or original_report.get('recovered_form_panels'))
        from crs_tools.changes import form_conditional_appearance as conditional

        projected_edit = donor is None and compile_original is not None and any(
            path.endswith('/Ext/Form.xml') and conditional.projection_needed(compile_original[path],compile_target[path])
            for path in compile_target.keys() & compile_original.keys())
        # Direct load may succeed while binding BSL by its former path instead of command UUID.
        stage_commands=False
        def compile_properties(files):
            return compile_with_projected_properties(compiler,source,before,compile_original,original_report,
                files,candidate,platform,xdto_projections=xdto_projections,storage_format=storage_format)

        try:
            if donor is not None:
                native_restored,native_export=stage_native_target(
                    compiler,donor,source,before,expected,original_files,original_report,candidate,platform,
                    storage_format=storage_format)
            elif projected_forms or projected_edit:
                appearance_records=compile_projected_forms(compiler,compiler_request,source,before,
                    compile_original,original_report,compile_target,candidate,platform,storage_format,
                    replacement_origin=replacement_origin)
                projected_forms = appearance_records is not None
            if donor is None and not projected_forms:
                stage_commands=bool(command_paths.reused)
            if project_xdto and not projected_forms and not stage_commands:
                # Direct load can change Package.bin without updating the controlled native state.
                if not compile_properties(compile_target):
                    raise ValueError('Cannot compile verified XDTO property states')
            elif donor is None and not projected_forms and not stage_commands:
                try:
                    exported,export_report=compile_extension_with_resources(compiler,compile_directory,candidate,platform,
                        original=original_files,report=original_report if original_files is not None else None,source_image=before)
                    if original_files is None and exported is not None:
                        original_files,original_report=exported,export_report
                        compile_original=(extension_form_properties.project(original_files,property_paths)
                                          if property_paths else original_files)
                except ibcmd_backend.CompilationRejected as error:
                    handled = (composite_constant_compile_error(error)
                               and compile_composite_constant_types(compiler,request,source,before,original_files,
                                    original_report if original_files is not None else {},compile_target,candidate,
                                    storage_format=storage_format,replacement_origin=replacement_origin))
                    message=str(error)
                    command_types=(error.codes=={'load_failed'} and 'CommonCommands/' in message
                                   and 'the loaded file does not export back to the edited tree' in message)
                    xdto_controls=adopted_xdto_compile_error(error)
                    adopted_children=(error.codes=={'load_failed'} and
                        'cannot change separately stored children while preserving the native adopted snapshot' in message)
                    external_children=(error.codes=={'load_failed'} and any(problem in message for problem in (
                        'nonempty ExternalDataSource requires a child codec','no form wrapper for owner folder ExternalDataSources',
                        'unsupported ExternalDataSource child kind or namespace'))
                        or error.codes=={'unsupported_changes'} and 'Tables/' in message and '/Forms/' in message)
                    if not handled and (xdto_controls or command_types or external_children or adopted_children):
                        if original_files is None:
                            original_files,original_report=reverse_export(
                                compiler,source,platform,compiler.work/'retained-property-source-export')
                            verify_xml_root(original_files,before.manifest.root_id)
                            command_paths=command_module_changes(original_files,expected)
                            compile_original=(extension_form_properties.project(original_files,property_paths)
                                              if property_paths else original_files)
                        tables=original_report.get('recovered_grouped_properties',{}) if external_children else {}
                        if xdto_controls or tables:
                            handled=compile_properties(compile_target)
                        if not handled and (tables or adopted_children):
                            handled=extension_scoped_records.compile_adopted_children(
                                compiler,source,before,compile_original,compile_target,compile_directory,candidate,platform,
                                tables=tables.keys(),include_owners=adopted_children,
                                compile_remainder=compile_remainder,export_target=reverse_export)
                        if not handled and command_types:
                            handled=extension_scoped_records.compile_command_types(
                                compiler,source,before,compile_original,compile_target,candidate,platform,compile_remainder,
                                storage_format=storage_format)
                    if not handled:
                        if error.codes!={'no_changes'}:
                            raise
                        if not (property_edits or inside_identity_projection):
                            if original_files is None:
                                original_files,original_report=reverse_export(
                                    compiler,source,platform,compiler.work/'unchanged-extension-export')
                                compile_original=original_files
                            verify_export(original_files,expected)
                        shutil.copyfile(source,candidate)
        except ibcmd_backend.CompilationRejected:
            if donor is not None or projected_forms:
                raise
            other_fallback=any(native_streams.template_files((name,)) or extension_scoped_records.input_path(name)
                               or recompiled_declaration_path(name) or name.endswith('/Ext/CommandModule.bsl')
                               or assignment_input(name) for name in expected)
            form_fallback=(original_files is None and platform_profiles.legacy(platform)
                           and any(name.endswith('/Ext/Form.xml') for name in expected))
            if not (other_fallback or form_fallback):
                raise
            if original_files is None:
                original_files,original_report=reverse_export(compiler,source,platform,compiler.work/'original-extension-export')
                command_paths=command_module_changes(original_files,expected)
            compile_original=(extension_form_properties.project(original_files,property_paths)
                              if property_paths else original_files)
            if original_report.get('recovered_form_appearance') or original_report.get('recovered_form_panels'):
                projected_forms=True
                appearance_records=compile_projected_forms(compiler,compiler_request,source,before,
                    compile_original,original_report,compile_target,candidate,platform,storage_format,
                    replacement_origin=replacement_origin)
            elif not other_fallback:
                raise
            elif command_paths.moves or command_paths.reused:
                stage_commands=True
            elif not compile_assignment_fallback(compiler,source,before,compile_original,original_report,compile_target,candidate,platform,
                                                 storage_format=storage_format):
                assignments,states,source_bodies=extension_property_states.own_task_assignment_projection(
                    compile_original,compile_target,source,before)
                if assignments:
                    projected=assignments,states,request.get('_projected_resource_paths',()),{}
                    # The original export has already been used by the failed compiler attempt.
                    return compile_property_state_projection(request, inputs, expected, projected,
                                                             (source_bodies, set(), set()), resume)
                scoped=extension_scoped_records.compile_replacements(compiler,compile_original,compile_target,platform)
                if scoped is not None:
                    staged,staged_files,scoped_records=scoped
                    if staged_files.keys()==compile_original.keys() and all(
                            configuration_export.file_equal(path,staged_files,compile_original) for path in staged_files):
                        shutil.copyfile(source,candidate)
                    else:
                        try:
                            compile_extension_with_resources(compiler,staged,candidate,platform,original=original_files,
                                                             report=original_report,source_image=before)
                        except ibcmd_backend.CompilationRejected:
                            if not (compile_properties(staged_files)
                                    or compile_as_creations(compiler,compiler_request,compile_original,staged_files,
                                                            staged,candidate,platform,storage_format=storage_format)):
                                raise
                elif not (
                    extension_scoped_records.compile_reordered_children(
                        compiler,source,before,compile_original,compile_target,compile_directory,candidate,platform,
                        compile_target=compile_extension_with_resources)
                    or compile_as_creations(compiler,compiler_request,compile_original,compile_target,compile_directory,
                                         candidate,platform,storage_format=storage_format)
                    or extension_scoped_records.compile_stored_children(
                        compiler,source,before,compile_original,compile_target,compile_directory,candidate,platform,
                        compile_target=compile_extension_with_resources)
                ):
                    raise
        if stage_commands:
            try:
                compile_command_module_moves(compiler,compiler_request,source,compile_original,compile_directory,candidate,platform,command_paths)
            except ibcmd_backend.CompilationRejected:
                if not compile_command_moves_with_root_edits(compiler,compiler_request,source,before,compile_original,
                        original_report,compile_target,candidate,platform,command_paths,storage_format=storage_format):
                    raise
        after=extension_image.read(candidate)
        if (donor is None and before.collection_features!=after.collection_features
                and after.manifest.required_features==before.manifest.required_features):
            required=before.target_features(after)
            if required!=after.manifest.required_features:
                replacement=candidate.with_name('collection-features.cfe')
                after=extension_image.write_required_features(candidate,replacement,required)
                os.replace(replacement,candidate)
        if donor is None and not projected_forms and original_files is not None:
            appearance_records,_,_=form_appearance_records(compiler,source,before,compile_original,original_report,
                                                          compile_target,platform)
        # A rebuilt stream may already depend on changes in the staged CFE.
        scoped_streams={key:raw for key,raw in scoped_records.items() if '.' in key}
        early_streams=scoped_streams if projected_forms else {**scoped_streams,**appearance_records}
        if donor is None:
            early_streams.update(extension_resource_relations.restore_compiled_adopted_rights(
                source,before,candidate,after,expected))
        if early_streams:
            replacement=candidate.with_name('verified-resource-streams.cfe')
            after=extension_image.install_records(candidate,after,replacement,early_streams,storage_format=storage_format)
            os.replace(replacement,candidate)
        if property_edits:
            after=extension_form_properties.patch_candidate(candidate,after,property_edits,
                                                             candidate.with_name('verified-form-properties.cfe'))
        changes=extension_image.delta(before,after,storage_format=storage_format)
        recovery_origin=replacement_origin or (source,before,original_files,{})
        try:
            actual,report=native_export or reverse_export(compiler,candidate,platform,compiler.work/'extension-export')
        except ibcmd_backend.CompilationRejected as error:
            if not error.codes or error.codes-{'opaque_export_refused','entry_export_failed'} or error.report is None:
                raise
            entries=error.report.get('export',{}).get('storage',{}).get('entries',())
            opaque={row['logical_key'] for row in entries if row.get('disposition')=='opaque'}
            failed={row['logical_key'] for row in entries if row.get('disposition')=='failed'}
            rebound_records,reference_records=recover_substituted_records(
                compiler,recovery_origin,expected,platform,opaque=opaque,failed=failed,requested=requested)
            if not (rebound_records or reference_records):
                raise
            replacement=candidate.with_name('recovered-opaque-records.cfe')
            after=extension_image.restore_packed(candidate,after,candidate,after,set(),replacement,
                                                replacements={**reference_records,**rebound_records})
            actual,report=reverse_export(compiler,replacement,platform,compiler.work/'recovered-opaque-export')
            os.replace(replacement,candidate)
            changes=extension_image.delta(before,after,storage_format=storage_format)
        reports=preserved_report_layouts(source,before,candidate,after,changes['changed'],actual,report,
                                         overlays=scoped_records,expected=expected)
        if original_xml is not None and binding is not None:
            retained_files=original_files
            if value_comparison:
                retained_files=original_files.select(original_files.keys())
                retained_files.update(value_comparison)
            restored=unchanged_forms(set(changes['changed'])-rebound_records.keys(),binding,retained_files,
                                     expected,actual,original_report,report)
        restored.update(unchanged_projected_streams(source,before,candidate,after,set(changes['changed']),report,
                                                    value_comparison,expected,original_files))
        moves=command_paths.moves
        restored.update(key for key,(old,new) in moves.items() if key in changes['changed']
                        and xml_compare.file_equal(new,original_files[old],expected[new]))
        replacements={**{key:raw for key,raw in scoped_records.items() if key not in scoped_streams},**reports}
        if restored or replacements:
            replacement=candidate.with_name('restored.cfe')
            after=extension_image.restore_packed(source,before,candidate,after,restored,replacement,
                                                replacements=replacements,storage_format=storage_format)
            actual,report=reverse_export(compiler,replacement,platform,compiler.work/'restored-extension-export')
            changes=extension_image.delta(before,after,storage_format=storage_format)
        if restored or replacements:
            os.replace(replacement,candidate)
        try:
            verify_export(actual,expected)
        except ValueError:
            additional,recompiled=recover_substituted_records(
                compiler,recovery_origin,expected,platform,actual=actual,requested=requested)
            recovered=additional|recompiled
            if not recovered:
                raise
            replacement=candidate.with_name('rebound-values.cfe')
            after=extension_image.restore_packed(candidate,after,candidate,after,set(),replacement,
                                                replacements=recovered)
            actual,report=reverse_export(compiler,replacement,platform,compiler.work/'rebound-values-export')
            verify_export(actual,expected)
            os.replace(replacement,candidate)
            changes=extension_image.delta(before,after,storage_format=storage_format)
            restored.difference_update(recovered)
            rebound_records.update(additional)
            reference_records.update(recompiled)
        def adoption_source_export():
            return (original_files if original_files is not None else
                    reverse_export(compiler,source,platform,compiler.work/'adoption-source-export')[0])

        registration_updates=adopted_registration_updates(
            source,before,candidate,after,changes,actual,platform,compiled=donor is None,main_cf=main_cf,
            original_export=adoption_source_export)
        if registration_updates:
            replacement=candidate.with_name('verified-adoption-registrations.cfe')
            after=extension_image.install_records(candidate,after,replacement,registration_updates)
            actual,report=reverse_export(compiler,replacement,platform,compiler.work/'verified-adoption-registrations')
            verify_export(actual,expected)
            os.replace(replacement,candidate)
            changes=extension_image.delta(before,after,storage_format=storage_format)
        extension_property_states.verify_xdto_result(xdto,expected,candidate,after)
        if storage_format is not None:
            verify_compatibility_fields(candidate,after,platform,target_mode)
        outputs=export_bindings(report,actual,set(changes['added']+changes['changed']),source=candidate,image=after)
        compiled_resources=compound_resources(outputs,actual)
        verified_resources={}
        record_verified_resources(verified_resources,compiled_resources)
        if moves or command_paths.reused:
            verify_command_module_changes(command_paths,original_report,original_files,report,actual,changes)
        if original_xml is not None:
            changed_resources=compiled_resources.keys()&set(changes['changed'])
            changed_resources.update(key for key in changes['changed'] if '.' in key
                and any(path.endswith(('/Ext/Template.xml','/Ext/Template.txt','/Ext/Template.bin')) for path in outputs[key]))
            previous=export_bindings(original_report,original_files,
                                     set(changes['removed'])|changed_resources|appearance_records.keys(),
                                     source=source,image=before)
            record_verified_resources(verified_resources,compound_resources(previous,original_files))
            for key,paths in previous.items():
                outputs[key]=sorted(set(outputs.get(key,()))|set(paths))
        inputs.checked_target('preparation')
        inputs.check_source('preparation')
        base=binding.report(changes) if binding is not None else None
        result_digest=limits.file_digest(candidate)
        if extension_image.stamp(candidate.stat())!=after.stamp:
            raise ValueError('Candidate CFE changed during verification')
    result=dict(output_sha256=result_digest,base_sha256=inputs.base_digest,
                target_fingerprint=inputs.target_digest,root_id=before.manifest.root_id,
                storage_format=after.manifest.storage_format,native_records=changes,record_outputs=outputs)
    if storage_format is not None:
        result['base_storage_format']=before.manifest.storage_format
    if base is not None:
        result['repository_base']=base
    if configuration_version is not None:
        result['configuration_version']=configuration_version
    result.update(verified_resources)
    if restored or native_restored:
        result['restored_native_records']=sorted(restored|native_restored)
    if appearance_records:
        result['preserved_form_appearance_bindings']=sorted(appearance_records)
    if moves:
        result['renamed_command_modules']=moves
    if command_paths.reused:
        result['reused_command_modules']=command_paths.reused
    if replacements:=command_paths.replacements():
        result['replaced_paths']=replacements
    if reports:
        result['preserved_report_layout_ids']=sorted(reports)
    visual_records=[key for key in scoped_records if any(
        path.startswith(('StyleItems/','CommonPictures/')) for path in outputs.get(key,()))]
    if visual_records:
        result['recompiled_visual_records']=sorted(visual_records)
    inline_records=[key for key in scoped_records if any(
        extension_scoped_records.data_path(path) for path in outputs.get(key,()))]
    if inline_records:
        result['recompiled_inline_records']=sorted(inline_records)
    if reference_records:
        result['recompiled_reference_bodies']=sorted(reference_records)
    if type_order:
        result['projected_type_order_files']=sorted(type_order)
    if value_names or value_comparison:
        from crs_tools.exports.configuration_inventory import projection_proofs

        if value_names:
            result['projected_value_name_files']=projection_proofs(value_names)
        if value_comparison:
            result['projected_value_comparison_files']=projection_proofs(value_comparison)
    for field,records in (('rebound_form_records',[key for key in rebound_records
                                                 if any(path.endswith('/Ext/Form.xml') for path in outputs.get(key,()))]),
                          ('rebound_flowchart_records',[key for key in rebound_records
                                                      if any(path.endswith('/Ext/Flowchart.xml') for path in outputs.get(key,()))]),
                          ('rebound_data_records',[key for key in rebound_records if '.' not in key])):
        if records:
            result[field]=sorted(records)
    return result,after,binding


def prepare(request):
    required={'base_cfe','directory','output_cfe','executable','platform'}
    if not required<=request.keys() or request.keys()-required-{'compiler_timeout_seconds','base_version_storage','resource_cf','main_cf'}:
        raise ValueError('Expected base_cfe, directory, output_cfe, executable and platform')
    if {'resource_cf','main_cf'}<=request.keys():
        raise ValueError('main_cf cannot be combined with resource_cf')
    source=Path(request['base_cfe']).resolve()
    destination=Path(request['output_cfe']).absolute()
    working=configuration_export.complete_directory(request['directory'])
    if destination.suffix.lower()!='.cfe':
        raise ValueError('Expected a .cfe output file')
    if destination.exists() or destination.is_symlink():
        raise ValueError('CFE output already exists')
    destination=destination.resolve()
    if working in destination.parents:
        raise ValueError('CFE output must be outside the XML source directory')
    with TemporaryDirectory(prefix='crs-extension-',dir=destination.parent) as stage:
        candidate=Path(stage)/'candidate.cfe'
        result,_,_=compile_verified(request,source,working,candidate)
        native_storage_file.publish_new(candidate,destination)
    result['output_cfe']=str(destination)
    return result
