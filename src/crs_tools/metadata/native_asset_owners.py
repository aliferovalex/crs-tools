"""Resolve native resource owners and names in a compiled XML inventory."""
from collections import defaultdict
from pathlib import PurePosixPath, PureWindowsPath
import re

from crs_tools.formats.xml_qnames import MD, XR
from crs_tools.metadata import metadata_structure, native_configuration_reader, native_streams

SCHEME = '{http://v8.1c.ru/8.3/xcf/scheme}'


def named_style_owners(objects,root):
    """Candidates from coherent descriptor names; callers bind bodies on use."""
    return {oid:dict(row['definition'],object_id=oid) for oid,row in objects.items()
        if row['definition'] and row['definition']['kind']=='StyleItem' and row['parent_id']==root}


def style_reference_owners(source,target,removed):
    """Resolve deleted names for validation; a current replacement wins by name."""
    styles={oid:row for oid,row in source.items() if row['kind']=='StyleItem'}
    styles.update({oid:row for oid,row in target.items() if row['kind']=='StyleItem'})
    active={row['name'] for oid,row in styles.items() if oid not in removed}
    return {oid:row for oid,row in styles.items() if oid not in removed or row['name'] not in active}


def asset_component(value):
    if not isinstance(value,str) or not value or value in ('.','..') or re.search(r'[<>:"/\\|?*\x00-\x1f]',value):
        raise ValueError('Unsupported native asset filename: '+repr(value))
    return value


def graphical_pictures(root):
    """Return exact item/file pairs for embedded graphical scheme pictures."""
    if root.tag != SCHEME + 'GraphicalSchema':
        raise ValueError('Unexpected graphical scheme XML root')
    pictures = set()
    for properties in root.findall(SCHEME + 'Items/*/' + SCHEME + 'Properties'):
        for picture in properties.findall(SCHEME + 'Picture'):
            for node in picture:
                if node.tag.rsplit('}', 1)[-1] != 'Abs':
                    continue
                if node.tag != XR + 'Abs' or len(node):
                    raise ValueError('Invalid graphical scheme picture path')
                pair = (asset_component(properties.findtext(SCHEME + 'Name')), asset_component(node.text))
                if any(value != value.strip().rstrip('.') or PureWindowsPath(value).is_reserved() for value in pair):
                    raise ValueError('Invalid graphical scheme picture path')
                if pair in pictures:
                    raise ValueError('Duplicate graphical scheme picture path')
                pictures.add(pair)
    return pictures


def asset_owners(records):
    """Map object, root-feature and inline UUIDs to their file family and owner."""
    owners={oid:dict(record,object_id=oid) for oid,record in records.items()}
    def add(oid,row):
        if oid in owners and owners[oid] is not row:raise ValueError('Duplicate native asset owner: '+str(oid))
        owners[oid]=row
    def children(record,node,path,object_id):
        for rule in metadata_structure.profile(record['kind'])['collections']:
            if rule['storage']!='inline_xml':continue
            for child in node.findall(MD+'ChildObjects/'+MD+rule['xml_name']):
                oid=child.get('uuid');name=child.findtext(MD+'Properties/'+MD+'Name')
                if not oid or not name:continue
                component=asset_component(name)
                child_path=str(PurePosixPath(path).with_suffix('')/metadata_structure.folder(rule['xml_name'])/component)+'.xml' if path is not None else None
                row=dict(kind=rule['item_type'],path=child_path,node=child,object_id=object_id)
                add(oid,row);children(row,child,child_path,object_id)
    for oid in records:
        record=owners[oid];node=record.get('node')
        if node is None:continue
        if record['kind']=='Configuration':
            for feature in node.findall(MD+'InternalInfo/'+XR+'ContainedObject'):
                if feature.findtext(XR+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS:
                    add(feature.findtext(XR+'ObjectId'),record)
        children(record,node,record.get('path'),oid)
    return owners


def assets(index):
    """Reuse ownership within an immutable CF/XML type index."""
    if not hasattr(index,'_asset_owners'):index._asset_owners=asset_owners(index.inventory)
    return index._asset_owners


def owned_records(index,image,oid,owners):
    """Reuse names for the complete index image and honor explicit subsets."""
    def owner(name):
        prefix,separator,_=name.partition('.')
        row=owners.get(prefix) if separator else None
        return row.get('object_id') if row is not None else None

    if image is not getattr(index,'image',None):
        return {name:image[name] for name in image if owner(name)==oid}

    if not hasattr(index,'_owned_asset_names'):
        by_owner=defaultdict(list)
        for name in image:
            key=owner(name)
            if key is not None:by_owner[key].append(name)
        index._owned_asset_names=by_owner
    return {name:image[name] for name in index._owned_asset_names.get(oid,())}


def routes(records,*,codecs=None,standalone=False,allow_route=None):
    result={}
    owners=asset_owners(records)
    configuration_features={row['object_id'] for identity,row in owners.items() if row['kind']=='Configuration' and identity!=row['object_id']}
    for identity,record in owners.items():
        if record['kind']=='Configuration' and identity==record['object_id'] and identity in configuration_features:continue
        for suffix,rule in native_streams.routes(record['kind']).items():
            if codecs is not None and rule['codec'] not in codecs:continue
            if allow_route is not None and not allow_route(record['kind'],rule):continue
            if standalone and not native_streams.standalone_resource(rule):continue
            try:path=native_streams.export_path(record,rule)
            except ValueError:
                if rule['codec']=='Template':continue
                raise
            result[identity+suffix]=dict(owner_id=record['object_id'],path=path,codec=rule['codec'],kind=record['kind'])
            if rule['codec']=='Template':result[identity+suffix]['template_type']=record['node'].findtext(MD+'Properties/'+MD+'TemplateType')
    return result


def has_companions(route):
    return (route['codec'] in ('Help','Picture','ManagedForm','Flowchart','WSDefinition')
            or route['codec']=='Template' and route.get('template_type') in ('HTMLDocument','GraphicalSchema'))


def companion_directory(route):
    path=PurePosixPath(route['path'])
    return path.parent if route['codec']=='WSDefinition' else path.with_suffix('')


def module_binary_path(primary):
    return str(PurePosixPath(primary).with_suffix('.bin'))


def matches(route,path):
    primary=route['path'];codec=route['codec']
    if path==primary:return True
    if codec=='Module':return path==module_binary_path(primary)
    if codec=='WSDefinition':return PurePosixPath(path).parent==companion_directory(route)
    prefix=str(companion_directory(route))+'/'
    if not has_companions(route) or not path.startswith(prefix):return False
    if codec!='Template':return True
    parts=path[len(prefix):].split('/')
    if route['template_type']=='HTMLDocument':
        return len(parts)==1 or len(parts)==2 and parts[0]=='_files'
    return len(parts)==3 and parts[0]=='Items'
