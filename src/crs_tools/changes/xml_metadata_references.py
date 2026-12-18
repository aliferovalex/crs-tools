"""Read typed XML metadata references; never interpret arbitrary user text."""
import json,uuid
from functools import lru_cache
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape
from crs_tools.changes import metadata_type_references
from crs_tools.formats import xml_namespaces, xml_qnames
from crs_tools.changes import xml_compare
from crs_tools.runtime import resource_limits as limits

UI='http://v8.1c.ru/8.1/data/ui'
FORM='http://v8.1c.ru/8.3/xcf/logform'
SCHEME='{http://v8.1c.ru/8.3/xcf/scheme}'
STYLE='http://v8.1c.ru/8.1/data/ui/style'
ROLES='http://v8.1c.ru/8.2/roles'
EXTERNAL='http://v8.1c.ru/8.3/xcf/extrnprops'
COMMAND_INTERFACE_PATHS={
    'Command':('CommandsVisibility/Command/@name','CommandsPlacement/Command/@name','CommandsOrder/Command/@name'),
    'Role':('CommandsVisibility/Command/Visibility/xr:Value/@name','SubsystemsVisibility/Subsystem/Visibility/xr:Value/@name'),
    'CommandGroup':('CommandsPlacement/Command/CommandGroup','CommandsOrder/Command/CommandGroup','GroupsOrder/Group'),
    'Subsystem':('SubsystemsVisibility/Subsystem/@name','SubsystemsOrder/Subsystem'),
}
RESOURCE_PATHS={
    'ExchangePlanContent':('Item/Metadata',),
    'StandaloneContent':('UsedItem/Metadata','UnusedItem/Metadata','PriorityItem/Metadata','DataExchangeSettings/ExchangePlanUUID'),
    'HomePageWorkArea':tuple(column+'/Item/'+field
        for column in ('Column','LeftColumn','RightColumn') for field in ('Form','Visibility/xr:Value/@name')),
    'AccumulationRegisterAggregates':('Aggregate/Dimensions/Dimension/@ref',),
    'CommandInterface':tuple(path for paths in COMMAND_INTERFACE_PATHS.values() for path in paths),
}


@lru_cache(maxsize=1)
def schema():
    data=json.loads(Path(__file__).with_name('metadata_reference_schema_221.json').read_text(encoding='utf-8'))
    if data.get('schema')!=1 or data.get('xml_format')!='2.21':raise ValueError('Unknown metadata reference schema')
    return data


def resource_reference_nodes(root,paths):
    for path in paths:
        path,_,attribute=path.partition('/@')
        qualified='/'.join('{'+xml_namespaces.READABLE+'}'+part[3:] if part.startswith('xr:') else '{'+EXTERNAL+'}'+part for part in path.split('/'))
        for node in root.findall(qualified):
            value=node.get(attribute) if attribute else node.text
            if value and value.strip():yield node,attribute,value.strip()


def command_interface_slots(root):
    if root.tag!='{'+EXTERNAL+'}CommandInterface':return
    for kind,paths in COMMAND_INTERFACE_PATHS.items():
        for node,attribute,value in resource_reference_nodes(root,paths):
            yield kind,node,attribute,value


def external_form_command(value):
    parts=value.split('.')
    return all(part.isidentifier() for part in parts) and (
        len(parts)==2 and parts[0]=='CommonCommand'
        or len(parts)==4 and parts[0]!='Form' and parts[2] in ('Command','StandardCommand'))


def form_command_interface_slots(root):
    q='{'+FORM+'}'
    readable='{'+xml_namespaces.READABLE+'}'
    if root.tag != q+'Form':
        return
    for panel in ('NavigationPanel','CommandBar'):
        for item in root.findall(f'{q}CommandInterface/{q}{panel}/{q}Item'):
            for node in item.findall(q+'Command'):
                value=(node.text or '').strip()
                if external_form_command(value):
                    yield panel,'Command',node,'',value
            for node in item.findall(q+'CommandGroup'):
                value=(node.text or '').strip()
                kind,_,name=value.partition('.')
                if kind=='CommandGroup' and name.isidentifier():
                    yield panel,kind,node,'',value
            for node in item.findall(q+'Visible/'+readable+'Value'):
                value=(node.get('name') or '').strip()
                kind,_,name=value.partition('.')
                if kind=='Role' and name.isidentifier():
                    yield panel,kind,node,'name',value


def form_button_commands(root):
    q='{'+FORM+'}'
    for button in root.iter(q+'Button'):
        for node in button.findall(q+'CommandName'):
            value=(node.text or '').strip()
            if external_form_command(value):
                yield button,node,value


def form_interface_references(root):
    for _,_,_,_,value in form_command_interface_slots(root):
        yield value
    for _,_,value in form_button_commands(root):
        yield value


def replacement_names(references, *, style_items=False):
    return {name for name,kind in references if kind=='MDObjectRef'
            or style_items and kind=='OptionalStyleItemReference' and name.startswith('StyleItem.')}


def replace_values(raw, root, replacements, *, attribute=None):
    """Keep the original file bytes outside the selected typed values."""
    if not replacements:
        return raw
    attribute_name = None if attribute is None else attribute.encode('utf-8')
    parser = expat.ParserCreate(encoding='UTF-8')
    nodes = iter(root.iter())
    frames = []
    edits = []

    def opening(_name, _attributes):
        node, offset = next(nodes), parser.CurrentByteIndex
        frames.append((node, offset))
        if attribute_name is None or node not in replacements:
            return
        start = xml_compare.XML_TAG_NAME.match(raw, offset).end()
        end = xml_compare.XML_START_TAG.match(raw, offset).end()
        match = next((token for token in xml_compare.XML_ATTRIBUTE.finditer(raw, start, end)
                      if token[1] == attribute_name), None)
        if match is None:
            raise ValueError('Missing typed metadata reference attribute: '+attribute)
        value = escape(replacements[node], {'"': '&quot;', "'": '&apos;'})
        edits.append((match.start(2)+1, match.end(2)-1, value.encode('utf-8')))

    def closing(_name):
        node, offset = frames.pop()
        if attribute_name is not None or node not in replacements:
            return
        start = xml_compare.XML_START_TAG.match(raw, offset).end()
        end = parser.CurrentByteIndex
        contents = raw[start:end]
        if len(node) or b'<' in contents:
            raise ValueError('Unexpected markup inside a typed metadata reference')
        leading = contents[:len(contents) - len(contents.lstrip())]
        trailing = contents[len(contents.rstrip()):]
        edits.append((start, end, leading + replacements[node].encode('utf-8') + trailing))

    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    parser.Parse(raw, True)
    return apply_edits(raw, edits)


def apply_edits(raw, edits):
    # Views avoid a second copy of the unchanged ranges in large XML documents.
    view = memoryview(raw)
    parts = []
    offset = 0
    for start, end, value in sorted(edits):
        parts.extend((view[offset:start], value))
        offset = end
    parts.append(view[offset:])
    return b''.join(parts)


def subprocess_slots(root):
    if root.tag != SCHEME+'GraphicalSchema':
        return
    for point in root.findall(SCHEME+'Items/'+SCHEME+'SubBusinessProcess'):
        for node in point.findall(SCHEME+'Properties/'+SCHEME+'Subprocess'):
            yield point,node


def type_provider_paths(types):
    """Resolve generated type names to paths without reading provider declarations."""
    from crs_tools.metadata import metadata_type_sets
    from crs_tools.metadata import native_object_profiles

    for token in sorted(types-metadata_type_sets.profile().keys()):
        kind,name=metadata_type_references.reference_name(token)
        owners,parts=native_object_profiles.generated_owner_chain(kind),name.split('.')
        if len(owners)!=len(parts):
            raise ValueError('Invalid generated type provider owner path: '+token)
        yield tuple(zip(owners,parts))


def template_providers(text):
    """Classify declaration owners named by a whole template resource."""
    references,types=read(text)
    paths=dict.fromkeys(type_provider_paths(types),False)
    style_ids=set()
    for name,kind in references:
        if kind=='NativeStyleItemReference':
            style_ids.add(name)
        elif kind in ('OptionalStyleItemReference','PictureReference') or (
                kind=='MDObjectRef' and name.startswith(('BusinessProcess.','StyleItem.'))):
            provider,_,local=name.partition('.')
            path=((provider,local),)
            paths[path]=paths.get(path,True) and kind=='OptionalStyleItemReference'
    return dict(paths=sorted(paths.items()),style_ids=sorted(style_ids))


def read(text):
    xml_compare.document(text)
    root,scopes=xml_namespaces.parse(text);result=set();types=set();model=schema()
    style_values=set()
    if root.tag=='{'+FORM+'}Form':
        from crs_tools.changes.form_attribute_types import constant_fields,dynamic_declarations
        result.update(('Constant.'+name,'MDObjectRef') for name in constant_fields(root,scopes))
        result.update((path,'MDObjectRef') for _,path in dynamic_declarations(root,scopes).values() if path)
        result.update((value,'MDObjectRef') for value in form_interface_references(root))
    for resource,paths in RESOURCE_PATHS.items():
        if root.tag!='{'+EXTERNAL+'}'+resource:continue
        result.update((value,'MDObjectRef') for _,_,value in resource_reference_nodes(root,paths))
    if root.tag=='{'+ROLES+'}Rights':
        # Rights.object.name is a metadata path. Right names, restriction
        # expressions and template text are not metadata references.
        for node in root.findall('{'+ROLES+'}object/{'+ROLES+'}name'):
            if node.text and node.text.strip():result.add((node.text.strip(),'MDObjectRef'))
    if root.tag==SCHEME+'GraphicalSchema':
        from crs_tools.metadata.native_asset_owners import graphical_pictures
        graphical_pictures(root)
        for node in root.findall('.//'+SCHEME+'AddressingAttribute'):
            if node.get('ref'):result.add((node.get('ref'),'MDObjectRef'))
        for _,node in subprocess_slots(root):
            if node.text and node.text.strip():result.add((node.text.strip(),'MDObjectRef'))
        style_values.update(root.findall(SCHEME+'BackColor'))
        properties=root.findall(SCHEME+'Items/*/'+SCHEME+'Properties')
        style_values.update(node for group in properties for name in ('BackColor','LineColor','TextColor','Font')
                            for node in group.findall(SCHEME+name))
        style_values.update(root.findall(SCHEME+'Items/'+SCHEME+'Switch/'+SCHEME+'Properties/'+SCHEME+'Case/'+SCHEME+'backColor'))
    predef=xml_compare.PREDEF
    if root.tag==predef+'PredefinedData' and (key:=root.get(xml_qnames.XSI+'type')):
        family=xml_qnames.qname(key,scopes[root])
        if family==(predef[1:-1],'ChartOfAccountsPredefinedItems'):
            for node in root.iter(predef+'ExtDimensionType'):
                reference=node.get('name','').strip()
                if reference.startswith('ChartOfCharacteristicTypes.'):
                    result.add((reference,'DesignTimeRef'))
        if family==(predef[1:-1],'CalculationTypePredefinedItems'):
            for section in ('Base','Leading','Displaced'):
                for node in root.findall(f'{predef}Item/{predef}{section}/{predef}CalculationType'):
                    reference=(node.text or '').strip()
                    if reference.startswith('ChartOfCalculationTypes.'):
                        result.add((reference,'DesignTimeRef'))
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
        if typed_style or node in style_values:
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


def named_value_document(xml):
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>limits.get('export_file_bytes') or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid reference XML')
    return xml_namespaces.parse(xml)


def project_matching_names(original,target,sites,resolve,*,attribute=None):
    """Project proven XML reference sites without rewriting unrelated bytes."""
    before_root,before_scopes=named_value_document(original.decode('utf-8-sig'))
    before=dict(sites(before_root,before_scopes))
    names=resolve(set(before.values()))
    if not names:
        return original,target
    previous=replace_values(original,before_root,
        {node:names[ref] for node,ref in before.items() if ref in names},attribute=attribute)
    if original==target:
        return previous,previous
    root,scopes=named_value_document(target.decode('utf-8-sig'))
    current=replace_values(target,root,
        {node:names[ref] for node,ref in sites(root,scopes) if ref in names},attribute=attribute)
    return previous,current
