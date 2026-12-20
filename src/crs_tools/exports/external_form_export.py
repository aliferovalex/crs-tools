"""Reconcile shortened form export paths with native storage registrations."""
from bisect import bisect_left
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from tempfile import TemporaryDirectory
from pathlib import Path
import re

from crs_tools.compiler.compiler_report import CompilationRejected, require_export_disk_space
from crs_tools.metadata import native_identity
from crs_tools.exports import configuration_export as export
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_coverage
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader


VERSION_FAILURE = re.compile(
    r'ConfigDumpInfo\.xml not written: form ([a-f0-9-]{36}) has no canonical metadata reference')
UNRECOGNIZED_ENTRY = 'no legacy family decoder recognized this storage entry'
PATH_COLLISION = 'signature output_path_collision)'
UNAVAILABLE_OWNER = 'signature metadata_row_unavailable)'
EXTERNAL_CHILDREN = {
    'Configuration': {'ExternalDataSource'},
    'ExternalDataSource': {'Table', 'Cube'},
    'Table': {'Form'},
    'Cube': {'Form', 'DimensionTable'},
    'DimensionTable': {'Form'},
}


class UnavailableDeclaration(ValueError):
    """A partial export has no XML for an owner in the native chain."""


@dataclass(frozen=True)
class RegisteredForm:
    object_id: str
    shortened: str
    canonical: str
    qualified: str
    parent_id: str
    parent_kind: str
    missing: bool


def registered_forms(source, directory, platform, rows):
    """Resolve form paths by matching the CF UUIDs and the full owner tree."""
    from crs_tools.formats import cf_records

    with cf_records.open_compiler_image(source) as image:
        if set(image) != rows.keys():
            raise ValueError('External source export report does not cover the source CF')
        root = str(cf_records.root_identity(image['root']))
        return registered_form_paths(image, root, directory, platform, rows)


def registered_form_paths(image, root, directory, platform, rows, *, extension=False, short_layouts=()):
    from crs_tools.exports.partial_baseline import metadata, relative
    from crs_tools.changes.native_owner_paths import child_paths, stored_path

    def supported(oid, *, form=False):
        row = rows.get(oid)
        if form and row and missing_declaration(row,extension):
            return None
        if row is None or row['disposition'] != 'supported' or len(row['outputs']) != 1:
            raise UnavailableDeclaration('Missing declaration for external source export: ' + oid)
        return relative(row['outputs'][0])

    def walk(oid, kind, expected_path, name=None, owner=None, prefix=''):
        reported = supported(oid,form=kind=='Form')
        node = metadata(directory / reported, oid) if reported else None
        if node is not None and (node.tag != export.Q + kind or
                name is not None and node.findtext(export.Q+'Properties/'+export.Q+'Name') != name):
            raise ValueError('External source export differs from its native registration: ' + oid)
        docs = native.Parser(image[oid].decode('utf-8-sig')).documents()
        if oid == root:
            groups = native_configuration_reader.stored_collections(docs, root, platform,include_extension=extension)
        else:
            native_identity.common_identity(docs, oid, name)
            groups = native_object_reader.stored_collections(docs, kind)
        qualified = prefix+kind+'.'+name if name is not None else ''
        if kind == 'Form':
            if reported != expected_path or oid in short_layouts:
                parent_id, parent_kind, parent_name = owner
                relative_parent = metadata_structure.folder(parent_kind)+'/'+parent_name+'.xml'
                short = stored_path(parent_kind, relative_parent, 'Form', name)
                if reported not in (short,expected_path,None):
                    raise ValueError('Unexpected external source form path: ' + reported)
                if oid in short_layouts and short[:-4]+'/Ext/Form.xml' not in rows[oid+'.0']['outputs']:
                    raise ValueError('External form layout differs from its native registration: ' + oid)
                yield RegisteredForm(oid,short,expected_path,qualified,parent_id,parent_kind,reported is None)
            return
        if reported != expected_path:
            raise ValueError('External source owner export has an inconsistent path: ' + reported)
        positions = {}
        for (child_kind, child_name), (child_path, rule) in child_paths(node, expected_path).items():
            if child_kind not in EXTERNAL_CHILDREN[kind]:
                continue
            cls = rule['item_class_id']
            position = positions.get(cls, 0)
            registered = groups.get(cls, ())
            if position >= len(registered):
                raise ValueError('External source declaration includes an unregistered child: ' + child_path)
            child_prefix = qualified+'.' if qualified else ''
            yield from walk(registered[position],child_kind,child_path,child_name,(oid,kind,name),child_prefix)
            positions[cls] = position + 1
        for rule in native_rules(kind):
            cls = rule['item_class_id']
            if positions.get(cls, 0) != len(groups.get(cls, ())):
                raise ValueError('External source declaration omits registered children: ' + expected_path)

    return list(walk(root, 'Configuration', 'Configuration.xml'))


def opaque_entry(row, signature):
    return (row['disposition']=='opaque' and not row['outputs']
            and (row.get('message') or '').endswith(signature))


def missing_declaration(row, extension):
    if extension:
        return opaque_entry(row,PATH_COLLISION)
    return row['disposition']=='opaque' and not row['outputs'] and row.get('message')==UNRECOGNIZED_ENTRY


def native_rules(kind):

    return [row for row in metadata_structure.profile(kind)['collections']
            if row['storage'] == 'stored_name' and row['xml_name'] in EXTERNAL_CHILDREN[kind]]


def subsystem_references(read_body, rows, files, references):
    """Restore shortened form references using each native Content position."""
    from crs_tools.changes.partial_subsystem_content import qualify_form_references

    folder = metadata_structure.folder('Subsystem')
    edits = {}
    for oid, row in rows.items():
        if row['disposition'] != 'supported' or len(row['outputs']) != 1:
            continue
        name, = row['outputs']
        if not name.endswith('.xml') or set(name.split('/')[::2]) != {folder}:
            continue
        raw = files[name]
        restored = qualify_form_references(raw,lambda:read_body(oid),references.get)
        if restored != raw:
            edits[name] = restored
    return edits


def isolated_form_export(compiler, source, platform, form, peers):
    """Export a colliding form using its original UUID, owner and bytes."""
    from crs_tools.changes import compiled_image
    from crs_tools.formats import cf_records
    from crs_tools.metadata import native_collections
    from crs_tools.repository import cf_versions

    oid=form.object_id
    blocked={peer.object_id for peer in peers}
    with TemporaryDirectory(prefix='external-form-',dir=compiler.work) as temporary:
        scope, output=Path(temporary)/'source.cf',Path(temporary)/'xml'
        with cf_records.open_compiler_image(source) as image:
            projected=compiled_image.ImageEdits(image)
            for name in image:
                if name in blocked or '.' in name and name.partition('.')[0]!=oid:
                    projected.discard(name)
            available=projected.keys()
            for parent, kind in {(peer.parent_id,peer.parent_kind) for peer in peers}:
                projected[parent]=native_collections.project_members(image[parent],parent,kind,platform,available)
            versions=cf_versions.versions(image['versions'])
            projected['versions']=cf_versions.version_bytes(
                {name:version for name,version in versions.items() if not name or name in available})
            selected={name for name in available if name.partition('.')[0]==oid}
            cf_records.write_cf(scope,projected,file_backed=True)
        try:
            report=compiler.execute('cf','export',scope,output,'--platform',platform)
        except CompilationRejected as error:
            if error.codes!={'entry_export_failed'} or error.report is None:
                raise
            require_export_disk_space(error.report)
            report=error.report
        return read_isolated_form(scope,output,report,form,selected)


def read_isolated_form(scope, output, report, form, selected):
    from crs_tools.runtime import resource_limits as limits
    from crs_tools.exports.partial_baseline import metadata, relative

    oid,short,canonical=form.object_id,form.shortened,form.canonical
    if (report.get('command')!='export' or report.get('schema_version')!=1
            or Path(report.get('input','')).resolve()!=scope or Path(report.get('output_dir','')).resolve()!=output):
        raise ValueError('Scoped external form export returned a foreign report')
    rows={row['logical_key']:row for row in report['export']['storage']['entries']}
    if any(rows.get(key,{}).get('disposition')!='supported' for key in selected):
        raise ValueError('Scoped export omitted an external form record: '+oid)
    prior,=rows[oid]['outputs']
    if prior not in (short,canonical):
        raise ValueError('Unexpected scoped external form path: '+prior)
    node=metadata(output/prior,oid)
    if node.tag!=export.Q+'Form' or node.findtext(export.Q+'Properties/'+export.Q+'Name')!=Path(canonical).stem:
        raise ValueError('Scoped external form declaration differs from the native owner')
    prefix=prior.removesuffix('.xml')+'/'
    recovered={}
    for key in selected:
        recovered[key]={}
        for name in rows[key]['outputs']:
            path=output/relative(name)
            if path.resolve()!=path or not path.is_file() or path.stat().st_size>limits.get('export_file_bytes'):
                raise ValueError('Missing or unsafe scoped external form file: '+name)
            if name==prior:
                target=canonical
            elif name.startswith(prefix):
                target=canonical.removesuffix('.xml')+'/'+name[len(prefix):]
            else:
                raise ValueError('Unexpected scoped external form companion: '+name)
            recovered[key][target]=path.read_bytes()
    return recovered


def isolated_cfe_form(compiler, source, image, platform, form, peers):
    from crs_tools.changes import extension_image
    from crs_tools.metadata import native_collections

    blocked={peer.object_id for peer in peers}
    omitted={key for key in image.records if key.partition('.')[0] in blocked}
    available=image.records.keys()-omitted
    selected={key for key in available if key.partition('.')[0]==form.object_id}
    with TemporaryDirectory(prefix='external-form-',dir=compiler.work) as temporary:
        scope,output=Path(temporary)/'source.cfe',Path(temporary)/'xml'
        with extension_image.open_records(source,image) as records:
            replacements={parent:native_collections.project_members(records[parent],parent,kind,platform,available)
                          for parent,kind in {(peer.parent_id,peer.parent_kind) for peer in peers}}
        projected=extension_image.restore_packed(source,image,source,image,set(),scope,
                                                 replacements=replacements,omitted=omitted)
        if any(projected.records[key]!=image.records[key] for key in selected):
            raise ValueError('Scoped CFE changed the selected external form: '+form.object_id)
        try:
            report=compiler.export_extension(scope,output,platform)
        except CompilationRejected as error:
            if error.codes!={'opaque_export_refused'} or error.report is None:
                raise
            require_export_disk_space(error.report)
            report=error.report
        reported={row['logical_key'] for row in report['export']['storage']['entries']}
        if reported!=projected.records.keys()|{extension_image.MANIFEST}:
            raise ValueError('Scoped external form export does not cover the projected CFE')
        files=read_isolated_form(scope,output,report,form,selected)
        if form.canonical.removesuffix('.xml')+'/Ext/Form.xml' not in files[form.object_id+'.0']:
            raise ValueError('Scoped CFE export omitted the managed form layout: '+form.object_id)
        return files


def form_moves(directory, rows, files, forms):
    outputs = export_coverage.companion_outputs(
        {key:row['outputs'] for key,row in rows.items()}, files, files.__getitem__)
    claims = {}
    owned_by_form = {form.object_id:set() for form in forms}
    for key,paths in outputs.items():
        oid = key.partition('.')[0]
        if oid in owned_by_form:
            owned_by_form[oid].update(paths)
        for name in paths:
            claims.setdefault(name,set()).add(oid)
    names = sorted(files)
    occupied = {name.casefold() for name in files}
    moves = {}
    for form in forms:
        oid, prior, canonical=form.object_id,form.shortened,form.canonical
        prefix = prior[:-4] + '/'
        # A CFE can already have its declaration under the full owner chain.
        declaration, = rows[oid]['outputs']
        below = {declaration}
        for index in range(bisect_left(names,prefix),len(names)):
            name = names[index]
            if not name.startswith(prefix):break
            below.add(name)
        owned = owned_by_form[oid]
        if owned != below:
            raise ValueError('Unexpected companion ownership for external source form: ' + prior)
        if any(claims[name] != {oid} for name in owned):
            raise ValueError('Conflicting claim on external source form files: ' + prior)
        for old in owned - {canonical}:
            new = canonical if old == prior else canonical[:-4] + '/' + old[len(prefix):]
            if old in moves or new.casefold() in occupied:
                raise ValueError('External source form export path is already occupied: ' + new)
            occupied.add(new.casefold())
            moves[old] = new
    for new in moves.values():
        target=directory/new
        if target.resolve()!=target or target.exists():
            raise ValueError('Unsafe external source form export path: ' + new)
    return moves,occupied


def relocate_form_files(directory, rows, moves):
    for old,new in moves.items():
        target=directory/new
        target.parent.mkdir(parents=True,exist_ok=True)
        (directory/old).rename(target)
    for row in rows.values():
        row['outputs'] = [moves.get(name,name) for name in row['outputs']]


def is_short_form_declaration(path):
    parts=path.split('/')
    return (len(parts)==4 and parts[0] in ('Tables','Cubes','DimensionTables')
            and parts[2]=='Forms' and parts[3].endswith('.xml'))


def recover_cfe(source, directory, platform, report, *, compiler=None):
    """Relocate supported files or isolate verified CFE form collisions."""
    entries=report['export']['storage']['entries']
    short={row['logical_key'] for row in entries if any(is_short_form_declaration(path) for path in row['outputs'])}
    short_layouts={row['logical_key'][:-2] for row in entries if row['logical_key'].endswith('.0')
                   and any(path.endswith('/Ext/Form.xml') and is_short_form_declaration(path[:-len('/Ext/Form.xml')]+'.xml')
                           for path in row['outputs'])}
    short.update(short_layouts)
    missing_ids={row['logical_key'] for row in entries if missing_declaration(row,True)}
    if report.get('ok') is False:
        if (not missing_ids or compiler is None
                or {item['code'] for item in report.get('errors',())}!={'opaque_export_refused'}):
            return None
    elif not short:
        return report

    from crs_tools.changes import extension_image
    from crs_tools.exports.partial_baseline import relative

    storage=report['export']['storage']
    opaque={row['logical_key'] for row in entries if row['disposition']=='opaque'}
    directory=Path(directory).resolve()
    files=export.index_files(directory,exclude={'.ibcmd'},file_backed=True)
    if (report.get('command')!='export' or report.get('schema_version')!=1
            or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=directory
            or report['export']['files_written']!=len(files)):
        raise ValueError('External form export report does not match the CFE export')
    rows={row['logical_key']:row for row in entries}
    if len(rows)!=len(entries) or any(row['logical_name']!=key or row['part_count']!=1 for key,row in rows.items()):
        raise ValueError('Invalid native inventory for external CFE form export')
    image=extension_image.read(source)
    if rows.keys()!=image.records.keys()|{extension_image.MANIFEST}:
        raise ValueError('External form export report does not cover the source CFE')
    if missing_ids:
        selected={key for key in image.records if key.partition('.')[0] in missing_ids}
        if (opaque!=selected or len(opaque)!=storage['opaque'] or storage['failed']
                or any(oid+'.0' not in selected for oid in missing_ids)
                or any(not opaque_entry(rows[key],UNAVAILABLE_OWNER) for key in selected-missing_ids)):
            return None
    for row in rows.values():
        if any(relative(path) not in files for path in row['outputs']):
            raise ValueError('External CFE form export reports a missing file')
    with extension_image.open_records(source,image) as records:
        forms=registered_form_paths(records,image.manifest.root_id,directory,platform,rows,
                                    extension=True,short_layouts=short_layouts)
        present=[form for form in forms if not form.missing]
        missing=[form for form in forms if form.missing]
        if {form.object_id for form in present}!=short or {form.object_id for form in missing}!=missing_ids:
            raise ValueError('External CFE form export differs from the native owner tree')
        moves,occupied=form_moves(directory,rows,files,present)
        content=subsystem_references(records.__getitem__,rows,files,{form.object_id:form.qualified for form in forms})
    recovered={}
    collisions=defaultdict(list)
    for form in forms:
        collisions[form.shortened.casefold()].append(form)
    for form in missing:
        peers=[candidate for candidate in collisions[form.shortened.casefold()] if candidate.object_id!=form.object_id]
        if not peers:
            raise ValueError('External CFE form collision lacks a proven peer: '+form.object_id)
        recovered.update(isolated_cfe_form(compiler,source,image,platform,form,peers))
    if recovered.keys()!=opaque:
        return None
    verify_recovered_files(directory,rows,recovered,occupied)
    if extension_image.stamp(Path(source).stat())!=image.stamp:
        raise ValueError('The source CFE changed during external form export')
    relocate_form_files(directory,rows,moves)
    write_recovered_files(directory,report,rows,recovered)
    if recovered:
        report.update(ok=True,errors=[])
    for path,raw in content.items():
        (directory/path).write_bytes(raw)
    for field in ('recovered_form_appearance','recovered_form_panels'):
        if field in report:
            report[field]={key:moves.get(path,path) for key,path in report[field].items()}
    report['recovered_external_form_paths']={form.canonical:form.shortened for form in forms}
    return report


def verify_recovered_files(directory, rows, recovered, occupied):
    from crs_tools.exports.partial_baseline import relative

    for key,paths in recovered.items():
        row=rows[key]
        if row['disposition']!='opaque' or row['outputs']:
            raise ValueError('Recovered form conflicts with a represented native record: '+key)
        for name in paths:
            target=directory/relative(name)
            if target.resolve()!=target or name.casefold() in occupied:
                raise ValueError('Unsafe or duplicate recovered form file: '+name)
            occupied.add(name.casefold())


def write_recovered_files(directory, report, rows, recovered):
    storage=report['export']['storage']
    for key,paths in recovered.items():
        row=rows[key]
        for name,raw in paths.items():
            path=directory/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        row.update(disposition='supported',outputs=sorted(paths))
        row.pop('message',None)
        storage['supported']+=1
        storage['opaque']-=1
        report['export']['files_written']+=len(paths)


def recover(source, directory, platform, report, *, allow_partial=False, compiler=None, indexed_subsystems=None):
    """Recover form paths from the versions diagnostic and native ownership."""
    if not isinstance(report, dict) or report.get('ok') is not False:
        return None
    storage = report.get('export', {}).get('storage', {})
    entries = storage.get('entries', ())
    failed = [row for row in entries if row.get('disposition') == 'failed']
    if not failed or len(failed) != 1 and not allow_partial:
        return None
    service = next((row for row in failed if row.get('logical_key') == 'versions'), None)
    if service is None:
        return None
    message = service.get('message')
    match = VERSION_FAILURE.fullmatch(message) if isinstance(message,str) else None
    if match is None:
        return None
    failing = next((row for row in entries if row.get('logical_key') == match[1]), {})
    paths = failing.get('outputs', ())
    if paths:
        if len(paths) != 1 or not isinstance(paths[0], str) or not is_short_form_declaration(paths[0]):
            return None
    elif compiler is None or failing.get('message')!=UNRECOGNIZED_ENTRY:
        return None

    from crs_tools.exports.partial_baseline import relative
    from crs_tools.exports.native_export_recovery import source_stamp

    directory = Path(directory).resolve()
    stamp=source_stamp(source)
    if (report.get('command') != 'export' or report.get('schema_version') != 1
            or Path(report.get('input','')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir','')).resolve() != directory
            or storage.get('schema_version') != 1 or storage.get('failed') != len(failed) or service.get('outputs')):
        raise ValueError('External source export report does not match the failed CF export')
    rows = {row['logical_key']:row for row in entries}
    if len(rows) != len(entries) or any(row['logical_name'] != key or row['part_count'] != 1 for key,row in rows.items()):
        raise ValueError('Invalid native inventory for external source export recovery')
    files = export.index_files(directory, exclude={'.ibcmd'}, file_backed=True)
    if 'ConfigDumpInfo.xml' in files or report['export']['files_written'] != len(files):
        raise ValueError('Unexpected version file or incomplete external source export')
    for row in rows.values():
        if any(relative(name) not in files for name in row['outputs']):
            raise ValueError('External source export reports a missing file')
    try:
        scoped_forms = registered_forms(source, directory, platform, rows)
    except UnavailableDeclaration:
        if allow_partial:
            return None
        raise
    collisions=defaultdict(list)
    for form in scoped_forms:
        collisions[form.shortened.casefold()].append(form)
    forms=[form for form in scoped_forms if not form.missing]
    missing=[form for form in scoped_forms if form.missing and len(collisions[form.shortened.casefold()])>1]
    if match[1] not in {form.object_id for form in forms+missing} or missing and compiler is None:
        return None
    moves,occupied=form_moves(directory,rows,files,forms)
    recovered={}
    for form in missing:
        peers=[candidate for candidate in collisions[form.shortened.casefold()] if candidate.object_id!=form.object_id]
        recovered.update(isolated_form_export(compiler,source,platform,form,peers))
    if source_stamp(source)!=stamp:
        raise ValueError('The source CF changed during external form export')
    verify_recovered_files(directory,rows,recovered,occupied)
    from crs_tools.formats import cf_records

    with cf_records.open_cf_records(source,file_backed=True) as read:
        content=subsystem_references(lambda oid:read(oid)[1],rows,files,
                                     {form.object_id:form.qualified for form in forms+missing})
    relocate_form_files(directory,rows,moves)
    write_recovered_files(directory,report,rows,recovered)
    for name, raw in content.items():
        if indexed_subsystems is not None:
            indexed_subsystems[name]=(files[name],raw)
        (directory/name).write_bytes(raw)
    service.update(disposition='opaque', message='Use native versions for verified external source form paths')
    storage['failed'] -= 1
    storage['opaque'] += 1
    errors = ([dict(code='entry_export_failed', message=f"{storage['failed']} CF storage entries could not be exported")]
              if storage['failed'] else [])
    report.update(ok=not errors, errors=errors,
                  recovered_external_form_paths={form.canonical:form.shortened for form in forms})
    return report


@contextmanager
def indexed_paths(directory, forms, subsystems=None):
    """Present unchanged recovered files in the representation expected by the compiler index."""
    directory=Path(directory).resolve()
    moves=[]
    aliases=set()
    for canonical,prior in forms.items():
        declaration=directory/canonical
        short=directory/prior
        resources=declaration.with_suffix('')
        files=[(declaration,short)] if declaration.exists() else []
        files.extend((path,short.with_suffix('')/path.relative_to(resources))
                     for path in resources.rglob('*') if path.is_file())
        for path,alias in files:
            folded=str(alias).casefold()
            if (folded in aliases or alias.exists() or directory not in alias.parents
                    or directory not in path.parents or path.resolve()!=path or alias.resolve()!=alias):
                raise ValueError('Unsafe form path in the compiler index: '+str(alias))
            aliases.add(folded)
            moves.append((path,alias))
    relocated=[]
    restored={}
    try:
        for path,alias in moves:
            alias.parent.mkdir(parents=True,exist_ok=True)
            path.rename(alias)
            relocated.append((path,alias))
        for name,(original,recovered) in (subsystems or {}).items():
            path=directory/name
            if directory not in path.parents or path.resolve()!=path:
                raise ValueError('Unsafe subsystem path in the compiler index: '+name)
            if path.is_file() and path.read_bytes()==recovered:
                restored[path]=recovered
                path.write_bytes(original)
        yield
    finally:
        for path,raw in restored.items():
            path.write_bytes(raw)
        for path,alias in reversed(relocated):
            alias.rename(path)
