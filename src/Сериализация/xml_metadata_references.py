"""Read typed XML metadata references; never interpret arbitrary user text."""
import json,uuid
from functools import lru_cache
from pathlib import Path
import metadata_type_references,xml_namespaces,xml_qnames,xml_compare

UI='http://v8.1c.ru/8.1/data/ui'
FORM='http://v8.1c.ru/8.3/xcf/logform'
SCHEME='{http://v8.1c.ru/8.3/xcf/scheme}'
STYLE='http://v8.1c.ru/8.1/data/ui/style'
ROLES='http://v8.1c.ru/8.2/roles'
EXTERNAL='http://v8.1c.ru/8.3/xcf/extrnprops'
RESOURCE_PATHS={
    'ExchangePlanContent':('Item/Metadata',),
    'StandaloneContent':('UsedItem/Metadata','UnusedItem/Metadata','PriorityItem/Metadata','DataExchangeSettings/ExchangePlanUUID'),
    'HomePageWorkArea':tuple(column+'/Item/'+field
        for column in ('Column','LeftColumn','RightColumn') for field in ('Form','Visibility/xr:Value/@name')),
    'AccumulationRegisterAggregates':('Aggregate/Dimensions/Dimension/@ref',),
    'CommandInterface':('CommandsVisibility/Command/@name','CommandsVisibility/Command/Visibility/xr:Value/@name',
        'CommandsPlacement/Command/@name','CommandsPlacement/Command/CommandGroup',
        'CommandsOrder/Command/@name','CommandsOrder/Command/CommandGroup',
        'SubsystemsVisibility/Subsystem/@name','SubsystemsVisibility/Subsystem/Visibility/xr:Value/@name',
        'SubsystemsOrder/Subsystem','GroupsOrder/Group'),
}


@lru_cache(maxsize=1)
def schema():
    data=json.loads(Path(__file__).with_name('metadata_reference_schema_221.json').read_text(encoding='utf-8'))
    if data.get('schema')!=1 or data.get('xml_format')!='2.21':raise ValueError('Unknown metadata reference schema')
    return data


def read(text):
    xml_compare.document(text)
    root,scopes=xml_namespaces.parse(text);result=set();types=set();model=schema()
    if root.tag=='{'+FORM+'}Form':
        from form_attribute_types import constant_fields,dynamic_declarations
        result.update(('Constant.'+name,'MDObjectRef') for name in constant_fields(root,scopes))
        result.update((path,'MDObjectRef') for _,path in dynamic_declarations(root,scopes).values() if path)
    for resource,paths in RESOURCE_PATHS.items():
        if root.tag!='{'+EXTERNAL+'}'+resource:continue
        for path in paths:
            path,_,attribute=path.partition('/@')
            qualified='/'.join('{'+xml_namespaces.READABLE+'}'+part[3:] if part.startswith('xr:') else '{'+EXTERNAL+'}'+part for part in path.split('/'))
            for node in root.findall(qualified):
                value=node.get(attribute) if attribute else node.text
                if value and value.strip():result.add((value.strip(),'MDObjectRef'))
    if root.tag=='{'+ROLES+'}Rights':
        # Rights.object.name is a metadata path. Right names, restriction
        # expressions and template text are not metadata references.
        for node in root.findall('{'+ROLES+'}object/{'+ROLES+'}name'):
            if node.text and node.text.strip():result.add((node.text.strip(),'MDObjectRef'))
    if root.tag==SCHEME+'GraphicalSchema':
        from native_streams import graphical_pictures
        graphical_pictures(root)
        for node in root.findall('.//'+SCHEME+'AddressingAttribute'):
            if node.get('ref'):result.add((node.get('ref'),'MDObjectRef'))
        for node in root.findall('.//'+SCHEME+'SubBusinessProcess/'+SCHEME+'Properties/'+SCHEME+'Subprocess'):
            if node.text and node.text.strip():result.add((node.text.strip(),'MDObjectRef'))
    style_values=set()
    if root.tag=='{'+EXTERNAL+'}AdditionalIndexes':
        for node in root.findall('{'+EXTERNAL+'}AdditionalIndex/{'+EXTERNAL+'}Table'):
            if node.text and node.text.strip():result.add((node.text.strip(),'MDObjectRef'))
    if root.tag=='{'+EXTERNAL+'}Style':
        for item in root.findall('{'+EXTERNAL+'}Item'):
            name=item.get('name','')
            if name.startswith('StyleItem.'):result.add((name,'MDObjectRef'))
            style_values.update(child for child in item if child.tag in {'{'+EXTERNAL+'}'+kind for kind in ('Color','Font','Border')})
    for node in root.iter():
        # Picture.Ref is xs:string in the XSD; ibcmd's common picture codec
        # distinguishes CommonPicture.X from platform StdPicture.X.
        value=(node.text or '').strip()
        if node.tag=='{'+xml_namespaces.READABLE+'}Ref' and value.startswith('CommonPicture.'):
            result.add((value,'PictureReference'))
        if (node.text or '').strip():
            for kind in model.get('leaf_references',{}).get(node.tag,()):result.add((node.text.strip(),kind))
        if node.tag.startswith('{'+xml_namespaces.MD+'}') and node.find('{'+xml_namespaces.MD+'}Properties') is not None:
            kind=node.tag.split('}',1)[1]
            for rule in model['classes'].get(kind,()):
                for item in node.findall('/'.join(rule['path'])) if rule['path'] else (node,):
                    value=item.get(rule['attribute']) if rule.get('attribute') else item.text
                    if value and value.strip():result.add((value.strip(),rule['kind']))
        key=node.get(xml_qnames.XSI+'type')
        typed_style=False
        if key:
            namespace,name=xml_qnames.qname(key,scopes[node])
            if namespace==xml_namespaces.READABLE and name in model['reference_types'] and (node.text or '').strip():result.add((node.text.strip(),name))
            elif namespace==metadata_type_references.CONFIG_NAMESPACE:types.add('cfg:'+name)
            typed_style=namespace==UI and name in ('Color','Font','Border')
        if typed_style:
            for value in ((node.text or '').strip(),node.get('ref','')):
                if value.startswith('0:'):result.add((str(uuid.UUID(value[2:])),'NativeStyleItemReference'))
        # Read only typed UI property families. A literal "style:X" in
        # Comment/Title/BSL never becomes a dependency. Platform styles need
        # no metadata declaration; the selector includes matching StyleItems.
        namespace,_,local=node.tag[1:].partition('}') if node.tag.startswith('{') else ('','',node.tag)
        if typed_style or node in style_values or namespace in (UI,FORM,xml_namespaces.MD,xml_namespaces.READABLE) and local.endswith(('Color','Font','Border')):
            for value in (node.text or '',node.get('ref','')):
                if ':' not in value:continue
                try:uri,name=xml_qnames.qname(value.strip(),scopes[node])
                except ValueError:continue
                if uri==STYLE:result.add((name if name.startswith('StyleItem.') else 'StyleItem.'+name,'OptionalStyleItemReference'))
        if node.tag in ('{'+xml_namespaces.CORE+'}Type','{'+xml_namespaces.CORE+'}TypeSet'):
            value=metadata_type_references.declared_type(node,scopes)
            if value is not None:types.add(value)
    return result,types
