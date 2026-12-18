"""Whole metadata, BSL and managed forms over a proven addressed context.

ibcmd writes the body. Unsupported overlays fall back to ordinary context
compilation. The root prefix is checked at the compiler boundary.
"""
from crs_tools.storage.frozen_inputs import frozen_bytes
from pathlib import Path

from crs_tools.changes import calculation_register_search
from crs_tools.changes import compiled_metadata
from crs_tools.build import ibcmd_backend
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_asset_owners
from crs_tools.changes import external_dependencies
from crs_tools.compiler import common_attribute_references
from crs_tools.changes import module_commit
from crs_tools.changes.native_content import BoundChanges
from crs_tools.changes import object_changes
from crs_tools.build import addressed_content
from crs_tools.exports import object_view_context
from crs_tools.exports import object_xml_changes
from crs_tools.changes import object_resources
from crs_tools.exports import partial_baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import xml_compare, xml_metadata_references
from crs_tools.formats import xml_namespaces


def bind(request,context,working,snapshot,work,*,required_owner=None,working_snapshot=None):
    """Return overlay-verified contents without assembling a packet."""
    if working_snapshot is None:working_snapshot=snapshot
    definitions={row['definition']['path']:key for key,row in context.data['objects'].items() if row['definition']}
    metadata_names=set(snapshot)&definitions.keys();extra=set(snapshot)-metadata_names
    if not metadata_names:return None
    selected={definitions[name] for name in metadata_names}
    if required_owner is not None and required_owner not in selected:return None
    from crs_tools.exports.owner_declaration_export import needs_whole_owner

    original={};files={};options={};bindings={};records={};q='{'+xml_namespaces.MD+'}'
    bootstrap_paths=set()
    changed_references=set()
    for name in sorted(metadata_names):
        oid=definitions[name];context.declaration(oid)
        original[name]=frozen_bytes(context.frozen,name,context.data['files'][name])
        raw=(working/name).read_bytes()
        if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Addressed target files changed while reading')
        xml_compare.document(raw.decode('utf-8-sig'))
        source,_=xml_namespaces.parse(original[name].decode('utf-8-sig'))
        target,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        if (target.tag!=source.tag or len(target)!=1 or target[0].tag!=source[0].tag
                or target[0].get('uuid')!=oid):return None
        if compiled_metadata.topology(source)!=compiled_metadata.topology(target):return None
        if xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(raw.decode('utf-8-sig')):
            changed_references.add(name)
        files[name]=raw;bindings[name]=oid
        if needs_whole_owner(source[0]) or needs_whole_owner(target[0]):
            bootstrap_paths.add(name)
        records[oid]=dict(id=oid,**context.data['objects'][oid]['definition'],node=source[0])
        if records[oid]['kind'].endswith('Form'):
            if (source[0].findtext(q+'Properties/'+q+'FormType')!='Managed'
                    or name[:-4]+'/Ext/Form.xml' not in snapshot):return None
        options[name]='--common-module-xml' if context.data['objects'][oid]['definition']['kind']=='CommonModule' else '--metadata-xml'
    resources=object_resources.plan(context,records,snapshot);asset_keys={};optional_modules=set()
    for name in sorted(extra):
        info=resources['files'].get(name)
        if info is None or info['owner_id'] not in selected:return None
        owner=info['owner_id'];keys=set(info['streams'])&context.rows[owner]['externals'].keys()
        if len(keys)!=1:return None
        key=next(iter(keys));route=resources['routes'].get(key,{})
        codec=route.get('codec');option={'Module':'--module','ManagedForm':'--form-xml'}.get(codec)
        if option is None:return None
        if codec=='ManagedForm' and name==str(Path(route['path']).with_suffix('')/'Module.bsl').replace('\\','/'):
            if route['path'] not in snapshot:return None
            option='form-module';optional_modules.add(name)
        elif route['path']!=name:return None
        raw=(working/name).read_bytes()
        if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Addressed target files changed while reading')
        if option in ('--module','form-module'):
            module_commit.addressed_text(raw)
        else:xml_compare.document(raw.decode('utf-8-sig'))
        files[name]=raw;bindings[name]=key;options[name]=option;asset_keys[key]=owner
        resources['files'][name]['streams']=[key]
    for owner in sorted(set(asset_keys.values())):
        object_resources.read_source(context,owner,{key for key,value in asset_keys.items() if value==owner})
    for name in sorted(extra):
        if name in context.data['files']:
            original[name]=frozen_bytes(context.frozen,name,context.data['files'][name])
        elif name in optional_modules:original[name]=b''
        else:return None
        if name.endswith('.xml') and xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(files[name].decode('utf-8-sig')):return None
    absent_modules=optional_modules-context.data['files'].keys()
    removed=object_resources.replaced_files(context,resources,records)-files.keys()
    layout_by_module={name[:-4]+'/Module.bsl':name for name,option in options.items() if option=='--form-xml'}
    if removed-layout_by_module.keys():return None
    target_files=dict(files) if removed else files
    for name in sorted(removed):
        layout=layout_by_module[name];key=bindings[layout]
        # A whole existing layout authorizes clearing its embedded BSL slot.
        original[name]=frozen_bytes(context.frozen,name,context.data['files'][name])
        files[name]=b'';bindings[name]=key;options[name]='form-module'
        resources['files'][name]=resources['files'][layout]
    source_files={name:raw for name,raw in original.items() if name not in absent_modules}
    aliases=set()
    for oid,record in records.items():
        name=record['path']
        if record['kind']=='CalculationRegister' and calculation_register_search.verified_alias(
                name,original[name],files[name],context.image[oid],request['platform'],oid,record['name']):
            aliases.add(name)
    edited=sorted(name for name in files if name not in aliases and not xml_compare.file_equal(name,original[name],files[name]))
    if not edited:
        if partial_baseline.scan(working)!=working_snapshot:raise ValueError('Addressed target files changed during compilation')
        return unchanged(source_files,target_files)
    folder=work/'metadata-overlay';folder.mkdir()
    before={key:context.image[key] for key in selected|asset_keys.keys()};objects={oid:context.objects[oid] for oid in selected}
    from crs_tools.changes import owner_presentation_changes

    presentation_edits={}
    for path in edited:
        if options[path]=='--metadata-xml':
            oid=bindings[path]
            edit=owner_presentation_changes.plan(oid,records[oid],original[path],files[path])
            if edit is not None:presentation_edits[oid]=edit
    compiler_name='ibcmd-overlay-addressed-metadata'
    try:
        if len(presentation_edits)==len(edited) and all(
                owner_presentation_changes.supported(before[oid],edit) for oid,edit in presentation_edits.items()):
            source=context.read(set(presentation_edits)|{context.root})
            factory=dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                         compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
            with ibcmd_backend.Compiler(factory,base_free=True) as compiler:
                bodies,_=owner_presentation_changes.compile_records(compiler,context.data,request['platform'],source,presentation_edits)
            after=before|bodies
            compiler_name=owner_presentation_changes.COMPILER
        else:
            if changed_references or bootstrap_paths.intersection(edited):return None
            after=addressed_content.overlay(request,request['platform'],context.oid,objects,before,original,files,
                bindings,options,edited,Path(request['executable']),context.sources(),folder)
    except (ibcmd_backend.CompilationRejected,ibcmd_backend.ExportMismatch):return None
    omitted=set()
    for oid in sorted(selected):
        original_body=native.Parser(before[oid].decode('utf-8-sig')).documents()
        compiled_body=native.Parser(after[oid].decode('utf-8-sig')).documents()
        if (compiler_name!=owner_presentation_changes.COMPILER
                and compiled_metadata.guid_counts(original_body)!=compiled_metadata.guid_counts(compiled_body)):return None
        keys={key for key,owner in asset_keys.items() if owner==oid}
        assets=native_asset_owners.asset_owners({oid:records[oid]});kind=records[oid]['kind']
        if kind=='CommonAttribute':
            roles=common_attribute_references.roles(original_body)
            previous=native.metadata_relations(context.objects[oid][0][14])
            if roles!=common_attribute_references.roles(compiled_body) or any(
                    key!=oid and previous.get(key)!=flag for key,flag in roles.items()):
                return None
        if keys:
            old_refs=external_dependencies.stream_references(kind,oid,before[oid],{key:before[key] for key in keys},assets,partial=True)
            new_refs=external_dependencies.stream_references(kind,oid,after[oid],{key:after[key] for key in keys},assets,partial=True)
            if old_refs!=new_refs:return None
        expected={name:files[name] for name,key in bindings.items() if key==oid or asset_keys.get(key)==oid}
        # Every submitted definition is checked, including unchanged parents.
        # An accepted overlay may have silently ignored a requested property.
        try:
            rendered=object_xml_changes.export(Path(request['executable']),request['platform'],context.sources(),oid,
                folder/('verify-'+oid),overrides={key:raw for key,raw in after.items() if '.' not in key or key in keys},
                declaration_only=not keys,selected_assets=keys if keys else None,verify_form_owner=True)
        except object_xml_changes.ExportUnavailable:return None
        rendered,empty=object_resources.normalize_empty_exports(resources,expected,rendered,after,records)
        if set(rendered)!=set(expected) or any(not addressed_content.matches_addressed_export(name,raw,rendered.get(name),
                records[oid],after[oid],request['platform'],changed=name in edited) for name,raw in expected.items()):return None
        omitted.update(empty)
    if partial_baseline.scan(working)!=working_snapshot:raise ValueError('Addressed target files changed during compilation')
    review=dict(addressed=True,compiler=compiler_name,has_changes=True,
        complete_cf_required=False,changed_files=[name for name in edited if name not in removed],
        deleted_files=sorted(removed),
        diff=''.join(object_changes.text_diff(original[name].decode('utf-8-sig'),files[name].decode('utf-8-sig'),name) for name in edited),
        omitted_empty_files=sorted(omitted),
        compilation_context=dict(object_ids=sorted(context.exported),body_ids=sorted(context.frames),
            stream_names=sorted(set(context.image)-context.objects.keys())))
    contents={}
    for oid in sorted(selected):
        owned={oid}|{key for key,owner in asset_keys.items() if owner==oid}
        if all(before[key]==after[key] for key in owned):continue
        compiled_metadata.verify_update_owner(context.frames[oid],oid,context.objects,context.root,
            request['platform'],context.image.get)
        collections=object_view_context.plan(before[oid],oid,context.data['objects'][oid]['definition']['kind'],request['platform'])['collections']
        contents[oid]=addressed_content.compiled_content(oid,context.objects[oid],{key:before[key] for key in owned},{key:after[key] for key in owned},collections)
    if not contents:return unchanged(source_files,target_files)
    return BoundChanges(contents,after,source_files,target_files,review)


def unchanged(original,files):
    review=dict(has_changes=False,changed_files=[],deleted_files=[],diff='',complete_cf_required=False,captured=False,committed=False)
    return BoundChanges({},{},original,files,review)
