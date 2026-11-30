"""Classify owned CF streams; this module never converts their contents."""
from collections import defaultdict
import json
from pathlib import Path
import metadata_structure
import native_metadata as s
import native_resource_references
import uuid
import re
from pathlib import PurePosixPath, PureWindowsPath

SCHEME='{http://v8.1c.ru/8.3/xcf/scheme}'

_ROUTES = json.loads(Path(__file__).with_name('native_asset_routes.json').read_text(encoding='utf-8'))['routes']
CODEC_ROLES={'Module':'module','Help':'help','Predefined':'predefined','ManagedForm':'managed-form',
             'Flowchart':'flowchart',
             'Rights':'rights','Template':'template-content','CommandInterface':'command-interface',
             'HomePageWorkArea':'home-page','ExchangePlanContent':'exchange-plan-content','StandaloneContent':'standalone-content','Style':'style',
             'ClientApplicationInterface':'client-application-interface',
             'AdditionalIndexes':'additional-indexes','Aggregates':'aggregates'}
STRUCTURED_ROLES=frozenset(('managed-form','rights','template-content'))|frozenset(native_resource_references.READERS)
STRUCTURED_CODECS=frozenset(codec for codec,role in CODEC_ROLES.items() if role in STRUCTURED_ROLES)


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
    readable = '{http://v8.1c.ru/8.3/xcf/readable}'
    pictures = set()
    for properties in root.findall(SCHEME + 'Items/*/' + SCHEME + 'Properties'):
        for picture in properties.findall(SCHEME + 'Picture'):
            for node in picture:
                if node.tag.rsplit('}', 1)[-1] != 'Abs':
                    continue
                if node.tag != readable + 'Abs' or len(node):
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
    from configuration_export import folder
    import native_configuration_reader
    q='{http://v8.1c.ru/8.3/MDClasses}';xr='{http://v8.1c.ru/8.3/xcf/readable}'
    owners={oid:dict(record,object_id=oid) for oid,record in records.items()}
    def add(oid,row):
        if oid in owners and owners[oid] is not row:raise ValueError('Duplicate native asset owner: '+str(oid))
        owners[oid]=row
    def children(record,node,path,object_id):
        for rule in metadata_structure.profile(record['kind'])['collections']:
            if rule['storage']!='inline_xml':continue
            for child in node.findall(q+'ChildObjects/'+q+rule['xml_name']):
                oid=child.get('uuid');name=child.findtext(q+'Properties/'+q+'Name')
                if not oid or not name:continue
                component=asset_component(name)
                child_path=str(PurePosixPath(path).with_suffix('')/folder(rule['xml_name'])/component)+'.xml' if path is not None else None
                row=dict(kind=rule['item_type'],path=child_path,node=child,object_id=object_id)
                add(oid,row);children(row,child,child_path,object_id)
    for oid in records:
        record=owners[oid];node=record.get('node')
        if node is None:continue
        if record['kind']=='Configuration':
            for feature in node.findall(q+'InternalInfo/'+xr+'ContainedObject'):
                if feature.findtext(xr+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS:
                    add(feature.findtext(xr+'ObjectId'),record)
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
        return {name:raw for name,raw in image.items() if owner(name)==oid}

    if not hasattr(index,'_owned_asset_names'):
        by_owner=defaultdict(list)
        for name in image:
            key=owner(name)
            if key is not None:by_owner[key].append(name)
        index._owned_asset_names=by_owner
    return {name:image[name] for name in index._owned_asset_names.get(oid,())}


def routes(kind):
    """Export paths share the same format facts as dependency classification."""
    kind=family(kind)
    return {row['suffix']:row for row in _ROUTES if row['family']==kind}


def inline_unstructured_kind(kind,suffixes):
    """Return a unique inline family only for proven non-structured routes."""
    pending=[kind];seen=set();matches=set()
    while pending:
        owner=pending.pop()
        for row in metadata_structure.profile(owner)['collections']:
            child=row['item_type']
            if row['storage']!='inline_xml' or child in seen:continue
            seen.add(child);pending.append(child)
            rules=routes(child)
            if suffixes<=rules.keys():matches.add(child)
    if len(matches)!=1:return None
    child=next(iter(matches));rules=routes(child)
    if any(CODEC_ROLES.get(rules[suffix]['codec'],'opaque') in STRUCTURED_ROLES|{'opaque'} for suffix in suffixes):return None
    return child


def predefined_xml_type(kind):
    values=[row.get('xml_type') for row in routes(kind).values() if row['codec']=='Predefined']
    if len(values)!=1 or not values[0]:raise ValueError('Unknown predefined XML type for owner: '+kind)
    return values[0]


def decoder_context(kind,selected,available,loaded=(),*,required=True):
    """Real sibling records needed for ibcmd's source-family discovery only."""
    rules=routes(kind)
    if not isinstance(available,(set,frozenset)):available=set(available)
    loaded=set(loaded);result=set()
    for name in selected:
        owner,separator,suffix=name.partition('.')
        if not separator or rules.get('.'+suffix,{}).get('codec')!='StandaloneContent':continue
        candidates={owner+suffix for suffix,rule in rules.items() if rule['codec']=='Module'}&available
        if not candidates:
            if required:raise ValueError('ibcmd StandaloneContent export requires a real configuration module stream')
            continue
        result.add(sorted(candidates&loaded or candidates)[0])
    return result


def bootstrap_route(owners,name):
    """Known whole-file codecs; unsupported deferred/opaque payloads stay blocked."""
    identity,separator,suffix=name.partition('.');owner=owners.get(identity)
    if not separator or owner is None:return None
    rule=routes(owner['kind']).get('.'+suffix)
    if rule is None:return None
    if rule['codec'] in CODEC_ROLES or rule['codec'] in ('Picture','RawBinary') or rule['codec']=='Deferred' and rule['role']=='Schedule':return rule
    return None


def validate_writes(metadata,updates,*,body=None):
    """Reject known nonportable compiler output; unchanged streams stay opaque."""
    import metadata_identifiers
    kind=metadata_identifiers.class_labels().get(s.val(metadata[2]))
    owner=s.val(metadata[1])
    if kind=='Configuration':
        for name,raw in updates.items():
            if name.endswith('.b') and raw is not None:native_resource_references.validate_client_application_interface(raw)
        return
    if kind in ('Template','CommonTemplate'):
        raw=updates.get(owner+'.0')
        if raw is None:return
        if not isinstance(raw,bytes):raise ValueError('Expected compiled stream bytes')
        if body is None:raise ValueError('Template stream validation requires its compiled definition')
        if template_content_code(kind,body)=='8':
            # Designer 8.5.1 clears addressing in graphical templates on load/dump.
            native_resource_references.graphical_template_links(raw,allow_addressing=False)
        return
    if kind not in ('Document','AccumulationRegister'):return
    rules=routes(kind)
    for name,raw in updates.items():
        prefix,_,suffix=name.partition('.')
        if raw is None or prefix!=owner or rules.get('.'+suffix,{}).get('codec')!='AdditionalIndexes':continue
        if not isinstance(raw,bytes):raise ValueError('Expected compiled stream bytes')
        fields=set();native_resource_references.additional_indexes(raw,standard_fields=fields)
        # ibcmd's -4 round-trips internally but Designer 8.5.1 drops the
        # LineNumber selector on independent load/dump. Do not rewrite it.
        if -4 in fields:raise ValueError('Unsupported ibcmd AdditionalIndexes LineNumber field: '+name)


def export_path(record,route):
    """Primary XML-tree path; compound children belong to the same stream."""
    prefix=PurePosixPath('.') if record['kind']=='Configuration' else PurePosixPath(record['path']).with_suffix('')
    path=str(prefix/route['path'])
    if route['codec']=='Template':
        node=record.get('node');kind=None if node is None else next((n.text for n in node.iter() if n.tag.rsplit('}',1)[-1]=='TemplateType'),None)
        extension={'AddIn':'.bin','BinaryData':'.bin','TextDocument':'.txt',
            'DataCompositionSchema':'.xml','DataCompositionAppearanceTemplate':'.xml',
            'GraphicalSchema':'.xml','HTMLDocument':'.xml','SpreadsheetDocument':'.xml'}.get(kind)
        if extension is None:raise ValueError('Unsupported template export representation: '+str(kind))
        path+=extension
    return path


def identities(metadata):
    """A stream can belong to the object or a declared embedded feature."""
    group=metadata[13]
    if not isinstance(group,list) or not group or s.val(group[0])!=str(len(group)-1):
        raise ValueError('Invalid native stream feature map')
    values=[str(uuid.UUID(s.val(value))) for value in [metadata[1],*group[1:]]]
    if len(set(values))!=len(values):raise ValueError('Duplicate native stream owner identity')
    return set(values)


def select(metadata,names):
    owned=identities(metadata)
    return {name for name in names if '.' in name and name.partition('.')[0] in owned and name.partition('.')[2]}


def family(kind):
    if kind=='CommonForm':return kind
    if kind.endswith('Form'):return 'Form'
    return metadata_structure.profile(kind)['xml_name']


def template_content_code(kind, body):
    """Read the content discriminator from a CommonTemplate or owned Template."""
    documents = s.Parser(body.decode('utf-8-sig')).documents()
    if len(documents) != 1 or not isinstance(documents[0], list):
        raise ValueError('Unsupported template dependency definition')
    definition = documents[0]
    if len(definition) != 3 or not isinstance(definition[1], list) or len(definition[1]) != 3:
        raise ValueError('Unsupported template dependency definition')
    value = definition[1][2 if kind == 'CommonTemplate' else 1]
    if not isinstance(value, s.Atom) or value.quoted or not s.val(value).isdecimal():
        raise ValueError('Invalid template dependency content kind')
    return s.val(value)


def roles(kind, object_id, names, owners=None):
    """Unknown owned companions are opaque, not inferred from their bytes."""
    result={}
    for name in sorted(names):
        prefix,separator,suffix=name.partition('.')
        row=owners.get(prefix) if owners is not None else None
        valid=(row is not None and row['object_id']==object_id) if owners is not None else prefix==object_id
        if not separator or not suffix or not valid:
            raise ValueError('External stream belongs to another object: '+name)
        family_kind=row['kind'] if row is not None else kind
        route=routes(family_kind).get('.'+suffix)
        result[name]=CODEC_ROLES.get(route['codec'],'opaque') if route else 'opaque'
    return result
