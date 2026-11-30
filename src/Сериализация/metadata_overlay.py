"""Whole metadata, BSL and managed forms over a proven addressed context.

ibcmd writes the body. Unsupported overlays fall back to ordinary context
compilation; no application properties or collections are patched by CRS.
"""
from pathlib import Path

import compiled_metadata,ibcmd_backend,native_metadata as native,native_streams,external_dependencies
import common_attribute_references
import module_commit
from native_content import BoundChanges
import object_changes,object_commit,object_view_context,object_xml_changes,object_resources
import partial_baseline,partial_compilation,repository_cache
import xml_compare,xml_metadata_references,xml_namespaces
import resource_limits as limits


def prepare(request,context,working,snapshot,work):
    bound=bind(request,context,working,snapshot,work,required_owner=context.oid)
    return None if bound is None else object_commit.finalize_bound(request,context,bound)


def bind(request,context,working,snapshot,work,*,required_owner=None,working_snapshot=None):
    """Return overlay-verified contents without assembling a packet."""
    if working_snapshot is None:working_snapshot=snapshot
    definitions={row['definition']['path']:key for key,row in context.data['objects'].items() if row['definition']}
    metadata_names=set(snapshot)&definitions.keys();extra=set(snapshot)-metadata_names
    if not metadata_names:return None
    selected={definitions[name] for name in metadata_names}
    if required_owner is not None and required_owner not in selected:return None
    original={};files={};options={};bindings={};records={};q='{'+xml_namespaces.MD+'}'
    for name in sorted(metadata_names):
        oid=definitions[name];context.declaration(oid)
        original[name]=partial_compilation.frozen_file(context.frozen,name,context.data['files'][name]).read_bytes()
        raw=(working/name).read_bytes()
        if repository_cache.digest(raw)!=snapshot[name]['sha256']:raise ValueError('Addressed target files changed while reading')
        xml_compare.document(raw.decode('utf-8-sig'))
        source,_=xml_namespaces.parse(original[name].decode('utf-8-sig'))
        target,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        if (target.tag!=source.tag or len(target)!=1 or target[0].tag!=source[0].tag
                or target[0].get('uuid')!=oid):return None
        if (partial_compilation.topology(source)!=partial_compilation.topology(target)
                or xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(raw.decode('utf-8-sig'))):return None
        files[name]=raw;bindings[name]=oid
        records[oid]=dict(id=oid,**context.data['objects'][oid]['definition'],node=source[0])
        if records[oid]['kind'].endswith('Form'):
            if (source[0].findtext(q+'Properties/'+q+'FormType')!='Managed'
                    or name[:-4]+'/Ext/Form.xml' not in snapshot):return None
        options[name]='--common-module-xml' if context.data['objects'][oid]['definition']['kind']=='CommonModule' else '--metadata-xml'
    resources=object_resources.plan(context,records,snapshot);asset_keys={};module_keys={};optional_modules=set()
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
            if len(raw)>limits.get('module_bytes'):raise ValueError('Addressed BSL exceeds module_bytes')
            module_commit.text(raw.decode('utf-8-sig'))
        else:xml_compare.document(raw.decode('utf-8-sig'))
        if option=='--module':module_keys[key]=owner
        files[name]=raw;bindings[name]=key;options[name]=option;asset_keys[key]=owner
        resources['files'][name]['streams']=[key]
    for owner in sorted(set(asset_keys.values())):
        object_resources.read_source(context,owner,{key for key,value in asset_keys.items() if value==owner})
    for name in sorted(extra):
        if name in context.data['files']:
            original[name]=partial_compilation.frozen_file(context.frozen,name,context.data['files'][name]).read_bytes()
        elif name in optional_modules:original[name]=b''
        else:return None
        if name.endswith('.xml') and xml_metadata_references.read(original[name].decode('utf-8-sig'))!=xml_metadata_references.read(files[name].decode('utf-8-sig')):return None
    # A submitted whole resource authorizes companion removal. In particular,
    # unchanged Form.xml without its old Module.bsl is not a no-op. Let the
    # common lifecycle planner handle that deletion before comparing edits.
    if object_resources.replaced_files(context,resources,records)-files.keys():return None
    edited=sorted(name for name in files if not xml_compare.file_equal(name,original[name],files[name]))
    if not edited:
        if partial_baseline.scan(working)!=working_snapshot:raise ValueError('Addressed target files changed during compilation')
        return unchanged(original,files)
    folder=work/'metadata-overlay';folder.mkdir()
    before={key:context.image[key] for key in selected|asset_keys.keys()};objects={oid:context.objects[oid] for oid in selected}
    try:
        after=object_commit.overlay(request,request['platform'],context.oid,objects,before,original,files,
            bindings,options,edited,Path(request['executable']),context.sources(),folder)
    except ibcmd_backend.CompilationRejected:return None
    for key in module_keys:
        if module_commit.module_companions(before[key])!=module_commit.module_companions(after[key]):
            raise ValueError('Compiler changed non-text module companions')
    omitted=set()
    for oid in sorted(selected):
        original_body=native.Parser(before[oid].decode('utf-8-sig')).documents()
        compiled_body=native.Parser(after[oid].decode('utf-8-sig')).documents()
        if compiled_metadata.guid_counts(original_body)!=compiled_metadata.guid_counts(compiled_body):return None
        keys={key for key,owner in asset_keys.items() if owner==oid}
        assets=native_streams.asset_owners({oid:records[oid]});kind=records[oid]['kind']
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
        if set(rendered)!=set(expected) or any(not xml_compare.file_equal(name,raw,rendered.get(name)) for name,raw in expected.items()):return None
        omitted.update(empty)
    if partial_baseline.scan(working)!=working_snapshot:raise ValueError('Addressed target files changed during compilation')
    review=dict(addressed=True,compiler='ibcmd-overlay-addressed-metadata',has_changes=True,
        complete_cf_required=False,changed_files=edited,deleted_files=[],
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
        contents[oid]=object_commit.compiled_content(oid,context.objects[oid],{key:before[key] for key in owned},{key:after[key] for key in owned},collections)
    if not contents:return unchanged(original,files)
    return BoundChanges(contents,after,original,files,review)


def unchanged(original,files):
    review=dict(has_changes=False,changed_files=[],deleted_files=[],diff='',complete_cf_required=False,captured=False,committed=False)
    return BoundChanges({},{},original,files,review)
