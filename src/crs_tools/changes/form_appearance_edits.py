"""Coordinate compiler calls for verified conditional appearance changes in CF."""
from collections import ChainMap
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.changes import xml_compare
from crs_tools.changes.form_conditional_appearance import (
    APPEARANCE_TOKEN, first_rules, frozen_style_files, has_verified_rules,
    is_cf_overlay_rejection, prepare_layout_change, project_xml, projection_needed,
    style_colors, xml_uses_style_colors,
)
from crs_tools.compiler.compiler_report import CompilationRejected


def cf_overlay_rejected(compiler, key, raw, target, platform):
    """Distinguish a known rule failure from an ordinary CF overlay result."""
    from crs_tools.formats import cf_records
    from crs_tools.changes import module_commit

    if not has_verified_rules(raw):
        return False
    with TemporaryDirectory(prefix='cf-form-appearance-',dir=compiler.work) as temporary:
        folder = Path(temporary)
        base, result, layout = folder/'base.cf', folder/'result.cf', folder/'Form.xml'
        cf_records.write_fragment(base,module_commit.fragment(key,raw,None))
        layout.write_bytes(target)
        try:
            compiler.execute('cf','overlay',base,result,'--platform',platform,'--form-xml',key+'='+str(layout))
        except CompilationRejected as error:
            return is_cf_overlay_rejection(error)
    return False


def plan_cf_edits(compiler, platform, paths, read_original, original, target):
    selected = {key:path for key,path in paths.items()
                if path in original and path in target
                and (APPEARANCE_TOKEN in original[path] or first_rules(original[path],target[path]))
                and not xml_compare.file_equal(path,original[path],target[path])}
    if not selected:
        return {}
    source = read_original(set(selected))
    edits = {}
    styles = {}
    for key,path in selected.items():
        raw = source[key]
        if (not projection_needed(original[path],target[path])
                and not cf_overlay_rejected(compiler,key,raw,target[path],platform)):
            continue
        module = path.removesuffix('.xml')+'/Module.bsl'
        if not styles and (xml_uses_style_colors(original[path]) or xml_uses_style_colors(target[path])):
            styles = dict(source_styles=style_colors(original),target_styles=style_colors(target))
        edit = prepare_layout_change(path,raw,original[path],target[path],
                                     old_module=original.get(module,b''),new_module=target.get(module,b''),**styles)
        if edit is not None:
            edits[key] = edit
    return edits


def finish_cf_edits(compiler, platform, edits, compiled):
    from crs_tools.changes import module_commit

    streams = {}
    for key,edit in edits.items():
        updated = edit.restore(compiled[key] if edit.staged is not None else None)
        if not xml_compare.file_equal(edit.module_path,edit.old_module,edit.new_module):
            updated = module_commit.edit_embedded_form(compiler,key,edit.module_path,
                edit.before,updated,edit.old_module,edit.new_module,platform)
        streams[key] = updated
    return streams


def prepare_complete_edits(compiler, request, paths, before, original, target, source_records, target_records, objects):
    """Prepare complete CF form streams before the remaining XML changes compile."""
    from crs_tools.changes import complete_creation
    from crs_tools.ibcmd import Driver

    platform = request['platform']
    edits = plan_cf_edits(compiler,platform,{key:path for key,path in paths.items() if key in before},
                         lambda keys:{key:before[key] for key in keys},original,target)
    projected = {}
    routes = {}
    files = set()
    for key,edit in edits.items():
        files.update((edit.path,edit.module_path))
        if edit.staged is None:
            continue
        projected[edit.path] = edit.staged
        paths_to_compile = (edit.path,)
        if edit.old_module:
            projected[edit.module_path] = edit.old_module
            paths_to_compile += (edit.module_path,)
        routes[key] = dict(owner_id=key.partition('.')[0], paths=paths_to_compile)
    compiled = {}
    if routes:
        with Driver(request) as scoped:
            compiled,_ = complete_creation.compile_projection(scoped,before,platform,source_records,target_records,
                ChainMap(projected,target),objects,set(),rebound_streams=routes)
    return finish_cf_edits(compiler,platform,edits,compiled), files


def prepare_workspace_edits(compiler, platform, data, frozen, files, bindings, read_original):
    """Project only retained layouts owned by the verified workspace records."""
    from crs_tools.changes.partial_form_files import read_frozen_form_layout, supplied_form_routes

    originals = {}
    paths = {}
    for path in sorted(files.keys() & bindings.keys() & data['files'].keys()):
        key = bindings[path]
        entry = data['entries'].get(key, {})
        owner = entry.get('owner_id')
        definition = data['objects'].get(owner,{}).get('definition')
        if (definition is None or definition['kind'] not in ('Form','CommonForm')
                or path != definition['path'].removesuffix('.xml')+'/Ext/Form.xml'
                or entry.get('status')!='supported' or path not in entry['outputs'] or key!=owner+'.0'
                or data['files'][path]['owner_ids']!=[owner]):
            continue
        route = supplied_form_routes(data,{key:[('--form-xml',path,files[path])]},files)[key]
        original = read_frozen_form_layout(data,frozen,path)
        if APPEARANCE_TOKEN not in original and not first_rules(original,files[path]):
            continue
        paths[key] = path
        originals[path] = original
        if route['module'] in data['files']:
            originals[route['module']] = read_frozen_form_layout(data,frozen,route['module'])
    if any(xml_uses_style_colors(originals[path]) or xml_uses_style_colors(files[path]) for path in paths.values()):
        originals.update(frozen_style_files(data,frozen))
    edits = plan_cf_edits(compiler,platform,paths,read_original,originals,ChainMap(files,originals))
    if not edits:
        return files, edits
    staged = dict(files)
    for edit in edits.values():
        staged[edit.path] = edit.staged if edit.staged is not None else project_xml(files[edit.path])
        if edit.old_module:
            staged[edit.module_path] = edit.old_module
        else:
            staged.pop(edit.module_path,None)
    return staged, edits


def restore_workspace_cf(compiler, platform, candidate, edits):
    """Replace the temporary compiler records with the verified complete form streams."""
    from crs_tools.formats import cf_records

    if not edits:
        return
    compiled = cf_records.read_records(candidate,edits)
    records = finish_cf_edits(compiler,platform,edits,compiled)
    restored = candidate.with_suffix('.appearance.cf')
    cf_records.replace_records(candidate,restored,records,file_backed=True)
    restored.replace(candidate)
