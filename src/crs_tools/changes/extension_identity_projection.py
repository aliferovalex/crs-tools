"""Project verified CFE names before compiling renames and replacements."""

from collections import ChainMap
from xml.etree import ElementTree

from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_metadata
from crs_tools.exports import configuration_inventory
from crs_tools.changes import extension_image
from crs_tools.changes import extension_ownership
from crs_tools.changes.extension_data import adoption_bindings
from crs_tools.changes.extension_adopted_type import is_own
from crs_tools.metadata import native_asset_owners
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.changes import value_name_projection
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


Q = configuration_inventory.Q
ROOT_DECLARATIONS = {metadata_structure.folder(kind):kind for kind in
                     map(metadata_structure.xml_name,extension_ownership.STORED_ROOT_KINDS)}
CHILD_DECLARATIONS = {metadata_structure.folder(kind):kind for kind in extension_ownership.STORED_CHILD_KINDS}


def candidates(source, image, target):
    renamed = set()
    introduced = set()
    declared = {image.manifest.root_id}
    with extension_image.open_records(source,image) as records:
        for path in target:
            if not path.endswith('.xml'):
                continue
            parent = path.rpartition('/')[0]
            _,nested,folder = parent.rpartition('/')
            kind = (CHILD_DECLARATIONS if nested else ROOT_DECLARATIONS).get(folder)
            if kind is None:
                continue
            node = ElementTree.fromstring(target[path]).find(Q+kind)
            if node is None:
                continue
            belonging=node.findtext(Q+'Properties/'+Q+'ObjectBelonging')
            own=belonging in (None,'Own')
            oid = native_identity.identifier(node.get('uuid',''))
            adopted=(not nested and kind in extension_ownership.ADOPTABLE_ROOT_KINDS
                     and belonging=='Adopted' and oid in records)
            if not (own or adopted or kind in extension_ownership.FORMS):
                continue
            declared.add(oid)
            if oid not in records:
                introduced.add(oid)
                continue
            name = node.findtext(Q+'Properties/'+Q+'Name')
            try:
                body = native.Parser(records[oid].decode('utf-8-sig')).documents()
                prior = native.val(native_identity.common_identity(body,oid)[2])
            except ValueError:
                continue
            if prior!=name:
                renamed.add(oid)
    if introduced and all('.' in key or key in declared for key in image.records):
        introduced.clear()
    return renamed,introduced


def verified_owner(old, new, before, after, root, renamed=(), *, adopted_rename=False):
    oid,kind,owner_id = old['id'],old['kind'],old['parent_id']
    if (kind!=new['kind'] or owner_id!=new['parent_id'] or
            not (adopted_rename or all(is_own(row) for row in (old,new)))):
        raise ValueError('CFE declaration change requires verified ownership and the same parent: '+oid)
    cls=bound_class_id(old,before)
    if cls!=bound_class_id(new,after):
        raise ValueError('CFE declaration has a different registered class: '+oid)
    own_root = kind in extension_ownership.STORED_ROOT_KINDS and owner_id==root
    if not own_root and (kind not in extension_ownership.STORED_CHILD_KINDS or not all(
            extension_ownership.is_own_child_owner(items,owner_id,root,kind) for items in (before,after))):
        raise ValueError('CFE declaration change requires a supported own owner: '+oid)
    owner = before[owner_id]
    projected_path=owner['path']
    projected_name=renamed.get(owner_id,{}).get('name',owner['name'])
    ancestor=owner
    while ancestor is not None:
        final=after.get(ancestor['id'])
        if final is None or (ancestor['kind'],ancestor['parent_id'])!=(final['kind'],final['parent_id']):
            raise ValueError('CFE declaration change changes its owner chain: '+oid)
        if ancestor['id'] in renamed:
            prefix=ancestor['path'][:-4]
            projected_path=renamed[ancestor['id']]['path'][:-4]+projected_path[len(prefix):]
            break
        ancestor=before.get(ancestor['parent_id'])
    if (after[owner_id]['path'],after[owner_id]['name'])!=(projected_path,projected_name):
        raise ValueError('CFE declaration change requires a stable owner declaration: '+oid)
    return owner,cls


def change_name(raw, oid, old, new):
    text = raw.decode('utf-8-sig')
    name = native_identity.common_identity(native.Parser(text).documents(),oid,old)[2]
    return splice(raw,text,[(name.start,name.end,native.render(native.atom(new,True)))])


def order_type_references(raw,source,target,replacements):
    """Project the compiler order of verified generated types and stable primitives."""
    from crs_tools.changes import metadata_type_references as types

    text=raw.decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(text)
    if root.tag!=Q+'MetaDataObject' or not xml_compare.known_version(root):
        return raw
    pending=[(root,False)]
    moves={}
    while pending:
        node,preserve=pending.pop()
        if (space:=node.get(xml_compare.XML_SPACE)) is not None:
            preserve=space=='preserve'
        pending.extend((child,preserve) for child in node)
        if (node.tag!=Q+'Type' or preserve or node.attrib or (node.text or '').strip()
                or any(child.attrib or (child.tail or '').strip() for child in node)):
            continue
        arms=[child for child in node if child.tag in xml_compare.TYPE_DECLARATIONS]
        qualifiers=node[len(arms):]
        if (len(arms)<2 or any(len(child) for child in arms) or node[:len(arms)]!=arms
                or len({child.tag for child in qualifiers})!=len(qualifiers)
                or any(child.tag not in types.QUALIFIER_TAGS for child in qualifiers)):
            continue
        alternatives=[types.type_qname(child,scopes) for child in arms]
        names=['cfg:'+name for namespace,name in alternatives if namespace==types.CONFIG_NAMESPACE]
        if not all(name in source.aliases and name in target.aliases for name in names):
            continue
        def bindings(index):
            return [index.aliases['cfg:'+name] if namespace==types.CONFIG_NAMESPACE
                    else (types.PRIMITIVE_XML_KEYS.get((namespace,name)),None)
                    for namespace,name in alternatives]
        old,new=map(bindings,(source,target))
        if (not any(owner in replacements for _,owner in old)
                or any((old_type,old_owner)!=(new_type,new_owner) and replacements.get(old_owner)!=new_owner
                       for (old_type,old_owner),(new_type,new_owner) in zip(old,new))):
            continue
        before,after=([type_id for type_id,_ in bindings] for bindings in (old,new))
        if order:=types.alternative_order(before,after):
            for name in names:
                source.reference(name)
            # Native Pattern interleaves alternatives by TypeId. XML groups Type before TypeSet.
            ordered=xml_compare.grouped_type_order(node,[arms[position] for position in order]+qualifiers)
            moves.update((child,target_arm) for child,target_arm in zip(arms,ordered) if child is not target_arm)
    if not moves:
        return raw
    ordered=xml_compare._stage_element_order(text,root,moves).encode('utf-8')
    return (b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'')+ordered


def project_type_order(origin,target,platform):
    source,image,original,replacements=origin
    old,new=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
             for files in (original,target))
    updates={}
    with extension_image.open_records(source,image) as records:
        before=compiled_graph.TypeIndex(old,records,platform,include_extension=True)
        provider_names={name:owner for name,(_,owner) in before.aliases.items() if owner in replacements}
        if not provider_names:
            return updates
        after=compiled_graph.TypeIndex(new,{},platform,include_extension=True)
        names=[name.removeprefix('cfg:').encode() for name,owner in provider_names.items()
               if name in after.aliases and after.aliases[name][1]==replacements[owner]]
        if not names:
            return updates
        for oid in sorted(old.keys()&new.keys()):
            row=old[oid]
            path=row['path']
            if (path!=new[oid]['path'] or not is_own(row)
                    or not configuration_inventory.file_equal(path,original,target)):
                continue
            raw=target[path]
            if any(name in raw for name in names):
                projected=order_type_references(raw,before,after,replacements)
                if projected!=raw:
                    updates[path]=projected
    return updates


def _project_pictures(records,old,new,original,target,platform):
    from crs_tools.changes import declaration_name_projection
    from crs_tools.changes import graphical_picture_references
    from crs_tools.changes import native_picture
    from crs_tools.changes import role_name_projection

    names=role_name_projection.Names(old,new,set(),records.__getitem__,platform)
    owners={oid:row for oid,row in old.items()
            if row['kind'] in native_picture.DECLARATION_SLOTS and oid in new
            and native_picture.reference_label(row['node']) in names.renamed
            and is_own(row) and is_own(new[oid])}
    _,projected=declaration_name_projection.project(
        names,records,owners,new,original,target,platform,properties={declaration_name_projection.PICTURE})
    renamed_pictures={names.old[name][0]:name for name in names.renamed if name.startswith('CommonPicture.')}
    if not renamed_pictures:
        return projected
    codecs={'Flowchart','Template'}
    old_routes=native_asset_owners.routes(old,codecs=codecs)
    for key,route in native_asset_owners.routes(new,codecs=codecs).items():
        prior=old_routes.get(key)
        if (prior is None or (prior['codec'],prior['owner_id'])!=(route['codec'],route['owner_id'])
                or route['codec']=='Template' and (prior['template_type'],route['template_type'])!=(
                    'GraphicalSchema','GraphicalSchema')):
            continue
        old_path,path=prior['path'],route['path']
        if key not in records or old_path not in original or path not in target:
            continue
        previous,current=original[old_path],target[path]
        if not any(name.encode() in previous for name in renamed_pictures.values()):
            continue
        updated=graphical_picture_references.project_renamed_refs(records[key],previous,current,names,renamed_pictures)
        if updated!=current:
            projected[path]=updated
    return projected


def _retained_resource_bindings(image,old,new,original):

    retained={}
    for oid in old.keys() & new.keys():
        prior,final=old[oid],new[oid]
        if (prior['kind'] in extension_ownership.FORMS|value_name_projection.RESOURCE_OWNERS
                and prior['kind']==final['kind']
                and prior['parent_id']==final['parent_id']
                and is_own(prior) and is_own(final)):
            retained[oid]=prior
    routes=native_asset_owners.routes(retained,codecs=value_name_projection.RESOURCE_CODECS)
    bindings={}
    for key,route in routes.items():
        path=route['path']
        if path not in original or key not in image.records:
            continue
        if path in bindings:
            raise ValueError('Ambiguous native resource binding in CFE: '+path)
        bindings[path]=key
    return bindings


def project_names(source,image,original,target,renames,platform):
    if not renames and not any(value_name_projection.provider_path(path) for path in target):
        return {},{},{},{}
    from crs_tools.changes import type_name_projection

    old,new=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
             for files in (original,target))
    operations=[dict(object_id=oid,changed_files=[row['path']]) for oid,row in renames.items()]
    with extension_image.open_records(source,image) as records:
        pictures={}
        if any(row['kind']=='CommonPicture' for row in renames.values()):
            pictures=_project_pictures(records,old,new,original,target,platform)
        effective=target
        if pictures:
            effective=target.select(target.keys())
            effective.update(pictures)
        bindings=_retained_resource_bindings(image,old,new,original)
        prior_types,types=type_name_projection.project(records,bindings,old,new,original,effective,operations,platform)
        if types:
            if effective is target:
                effective=target.select(target.keys())
            effective.update(types)
        comparison,values=value_name_projection.project_complete(
            records,bindings,old,new,ChainMap(prior_types,original),effective,platform,comparison_at_target=True)
    return pictures,types,values,comparison


def verified_target(source,image,before,after,plan,platform):
    """Reproduce the compiler's name projections from the pinned source and submitted files."""
    if configuration_inventory.fingerprint(after)!=plan['target_fingerprint']:
        raise ValueError('Extension XML changed before generating the review')
    fields=('projected_picture_files','projected_type_name_files','projected_value_name_files')
    comparison_key='projected_value_comparison_files'
    if comparison_key not in plan and not any(field in plan for field in fields):
        return after,{}

    *projections,comparison=project_names(source,image,before,after,plan.get('renamed_declarations',{}),platform)
    if configuration_inventory.projection_proofs(comparison)!=plan.get(comparison_key,{}):
        raise ValueError('Extension value comparison changed before generating the review')
    effective=after.select(after.keys())
    for field,files in zip(fields,projections):
        if configuration_inventory.projection_proofs(files)!=plan.get(field,{}):
            raise ValueError('Extension name projection changed before generating the review: '+field)
        effective.update(files)
    return effective,comparison


def implicit_value_files(before,after,comparison):
    """A retained reference explains a change only if the entire projected file agrees."""
    return {path for path in comparison
            if path in before and not configuration_inventory.file_equal(path,before,after)
            and configuration_inventory.file_equal(path,comparison,after)}


def stage(source, image, original, target, identities, introduced, output, *, rename_projection=None):
    before, after = (configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
                     for files in (original,target))
    records = {}
    renames = {}
    replacements = {}
    displaced = {}
    root = image.manifest.root_id
    with extension_image.open_records(source,image) as native_records:
        for oid in sorted(identities,key=lambda oid:(before[oid]['path'].count('/'),oid)):
            old,new = before[oid],after[oid]
            if old['name']==new['name'] or old['path']==new['path']:
                raise ValueError('CFE declaration rename requires a changed name and path: '+oid)
            body=native_records[oid]
            adopted=(old['parent_id']==root and old['kind'] in extension_ownership.ADOPTABLE_ROOT_KINDS
                     and not is_own(old))
            if adopted:
                before_binding,after_binding=(adoption_bindings(row)[oid] for row in (old,new))
                common=native_identity.common_identity(native.Parser(body.decode('utf-8-sig')).documents(),oid,old['name'])
                if before_binding!=after_binding or native_identity.extension_registration_target(common)!=before_binding:
                    raise ValueError('CFE declaration rename changes the adopted base binding: '+oid)
            owner,cls = verified_owner(old,new,before,after,root,renamed=renames,adopted_rename=adopted)
            records[oid] = change_name(body,oid,old['name'],new['name'])
            renames[oid] = dict(old_name=old['name'],name=new['name'],old_path=old['path'],path=new['path'],
                                kind=old['kind'],owner_path=owner['path'],owner_kind=owner['kind'],owner_name=owner['name'],
                                class_id=cls,parent_id=old['parent_id'],
                                files=configuration_inventory.relocated_files(old,new))
        if introduced or renames:
            retired = {(row['parent_id'],row['kind'],row['name']):row
                       for oid,row in before.items() if oid not in after}
            occupied = {row['name'].casefold() for items in (before,after) for row in items.values()}
            for oid in sorted(introduced | renames.keys()):
                new = after[oid]
                old = retired.get((new['parent_id'],new['kind'],new['name']))
                if old is None:
                    continue
                verified_owner(old,new,before,after,root,renamed=renames)
                old_id = old['id']
                prefix = 'CRSReplace'+old_id.replace('-','')
                alias = prefix
                suffix = 0
                while alias.casefold() in occupied:
                    suffix += 1
                    alias = prefix+str(suffix)
                occupied.add(alias.casefold())
                records[old_id] = change_name(native_records[old_id],old_id,old['name'],alias)
                if oid in renames:
                    displaced[old_id] = oid
                else:
                    replacements[old_id] = oid,old['kind']
    if records:
        if rename_projection is not None and renames:
            if replacements:
                renamed_records={oid:records[oid] for oid in renames.keys()|displaced.keys()}
                extension_image.restore_packed(source,image,source,image,set(),rename_projection,replacements=renamed_records)
            else:
                output=rename_projection
        extension_image.restore_packed(source,image,source,image,set(),output,replacements=records)
    return output,renames,replacements,displaced


def relocated_paths(before, projected):
    source,target=(configuration_inventory.inventory(files.base,file_backed=True,files=files)[2]
                   for files in (before,projected))
    if source.keys()!=target.keys():
        raise ValueError('Projected CFE changed the source declaration inventory')
    paths={}
    for oid,old in source.items():
        new=target[oid]
        if (old['kind'],old['parent_id'])!=(new['kind'],new['parent_id']):
            raise ValueError('Projected CFE changed a source class or owner: '+oid)
        if old['path']!=new['path']:
            paths.update((prior,path) for path,prior in configuration_inventory.relocated_files(old,new).items())
    mapped={paths.get(path,path) for path in before}
    if len(mapped)!=len(before) or mapped!=projected.keys():
        raise ValueError('Projected CFE changed the source file inventory')
    return paths


def project_descriptors(objects, renames):
    """Project paths for existing and future writes without scheduling descendants."""
    for oid,row in renames.items():
        header=objects[oid][0]
        if tuple(native.val(header[field]) for field in (1,2,3,9))!=(oid,row['class_id'],row['parent_id'],row['old_name']):
            raise ValueError('Projected object differs from the original repository descriptor: '+oid)
    projected, _ = compiled_metadata.project_renames(objects, renames, {}, include_descendants=True)
    return projected
