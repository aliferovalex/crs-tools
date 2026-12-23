"""Compare complete XML trees and validate metadata names."""
import re
from pathlib import Path
from functools import lru_cache
from html.parser import HTMLParser
from xml.etree import ElementTree
from xml.parsers import expat
from xml.sax.saxutils import escape
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames
from crs_tools.formats import xml_type_text

Q = xml_qnames.MD
PREDEF='{http://v8.1c.ru/8.3/xcf/predef}'
ROLES='{http://v8.1c.ru/8.2/roles}'
FORM='{http://v8.1c.ru/8.3/xcf/logform}'
DCS_VALUE='{http://v8.1c.ru/8.1/data-composition-system/core}value'
UI='http://v8.1c.ru/8.1/data/ui'
EXTERNAL='{http://v8.1c.ru/8.3/xcf/extrnprops}'
READABLE=xml_qnames.XR
SPREADSHEET='{http://v8.1c.ru/8.2/data/spreadsheet}'
XML_SPACE='{http://www.w3.org/XML/1998/namespace}space'
TYPE_DECLARATIONS={xml_type_text.Q+'Type',xml_type_text.Q+'TypeSet'}
TYPE_QUALIFIERS={xml_type_text.Q+name for name in
                 ('StringQualifiers','NumberQualifiers','DateQualifiers','BinaryDataQualifiers')}
DOCUMENT_FORM_DEFAULTS=(('AutoTime','CurrentOrLast'),('UsePostingMode','Auto'),('RepostOnWrite','true'))
# Standard 2.21 root order from ibcmd-rs form/xml_2_21_order.rs.
FORM_ROOT_ORDER={FORM+name:index for index,name in enumerate((
    'Title','Width','Height','WindowOpeningMode','EnterKeyBehavior','AutoSaveDataInSettings','SaveDataInSettings',
    'SaveWindowSettings','SettingsStorage','AutoTitle','AutoURL','Group','HorizontalSpacing','VerticalSpacing',
    'ChildItemsWidth','HorizontalAlign','VerticalAlign','AutoFillCheck','Customizable','Enabled','ChildrenAlign',
    'ChildItemsTitleLocation','CommandBarLocation','VerticalScroll','ScalingMode','ConversationsRepresentation',
    'MobileDeviceCommandBarContent',
    'CommandSet','ShowTitle','ShowCloseButton','CollapseItemsByImportanceVariant','CreateButtonsGroupTitle','WindowViewMode',
    'ShowCommandBar','AutoTime','UsePostingMode','RepostOnWrite','UseForFoldersAndItems','ReportResult','DetailsData',
    'ReportFormType','VariantAppearance','AutoShowState','CustomSettingsFolder','ReportResultViewMode',
    'ViewModeApplicationOnSetReportResult','GroupList','Scale','AutoCommandBar','Events','ChildItems','Attributes',
    'Commands','Parameters','CommandInterface',
))}
XML_START_TAG=re.compile(rb"""<(?:[^<>"']|"[^"]*"|'[^']*')*>""")
XML_TAG_NAME=re.compile(rb'<[^\s/>]+')
XML_ATTRIBUTE=re.compile(rb"""([^\s=]+)\s*=\s*("[^"]*"|'[^']*')""")
XML_PREFIX_DECLARATION=re.compile(rb"""\s+xmlns:([^\s=]+)\s*=\s*(?:"[^"]*"|'[^']*')""")
# Prefixes the ibcmd-rs WebService exporter uses from the document root.
XDTO_ROOT_PREFIXES=('xs','v8','xsi','v8ui','app','cfg','ent','xr','xen','style','web','win','lf','cmi','sys','xpr')
COMMAND_SECTIONS=('CommandsVisibility','CommandsPlacement','CommandsOrder','SubsystemsVisibility','SubsystemsOrder','GroupsOrder')
XML_BINARY_FILES={'Ext/StandaloneConfigurationContent.bin':EXTERNAL+'StandaloneContent'}
HELP_DOCTYPE=b'<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN">'
TEMPLATE_FILES='8eb4fad1-1fa6-403e-970f-2c12dbb43e23_files/'
HTML_ATTRIBUTE=re.compile(r'''\s+([^\s/=>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?''')
WSDL='{http://schemas.xmlsoap.org/wsdl/}'
XSD_TAG='{'+xml_qnames.XSD+'}'
WSDL_SCHEMA_QNAME_ATTRIBUTES=frozenset(('type','base','ref','itemType','substitutionGroup'))


def template_page(raw):
    """Compare the two observed attachment URL spellings, never rewrite files.

    Keep all other HTML bytes and attribute syntax. A real HTML tokenizer keeps
    matching text in comments, script strings and ordinary text out of scope.
    Latin-1 is only a reversible byte mapping for source offsets.
    """
    text=raw.decode('latin-1');edits=[];lines=[0]
    lines.extend(match.end() for match in re.finditer('\n',text))
    class Page(HTMLParser):
        def handle_starttag(self,tag,attrs):
            if len(attrs)!=len({name for name,_ in attrs}):return
            token=self.get_starttag_text();head=re.match(r'<[^\s/>]+',token)
            if head is None:return
            position=head.end();changes=[]
            while True:
                attribute=HTML_ATTRIBUTE.match(token,position)
                if attribute is None:break
                position=attribute.end()
                if attribute[1].lower() not in ('src','href'):continue
                group=next((group for group in (2,3,4) if attribute[group] is not None),None)
                if group is not None and attribute[group].startswith(TEMPLATE_FILES):
                    start,end=attribute.span(group);changes.append((start,start+len(TEMPLATE_FILES),'_files/'))
            if token[position:].strip() not in ('>','/>'):return
            line,column=self.getpos();offset=lines[line-1]+column
            edits.extend((offset+start,offset+end,value) for start,end,value in changes)
        handle_startendtag=handle_starttag
    parser=Page(convert_charrefs=False)
    try:parser.feed(text);parser.close()
    except (AssertionError,ValueError):return raw
    for start,end,value in reversed(edits):text=text[:start]+value+text[end:]
    return text.encode('latin-1')


def opaque_companion(name):
    """Recognize attachment slots in canonical configuration export paths."""
    parts=str(name).replace('\\','/').split('/')
    if len(parts)==4 and parts[0]=='WSReferences' and parts[2]=='Ext':
        return parts[-1]!='WSDefinition.xml'
    for index in range(0,len(parts)-2,2):
        if parts[index]!='Ext':continue
        resource=parts[index+1];tail=parts[index+2:]
        if resource in ('Help','Template'):
            return len(tail)>1 or Path(tail[0]).suffix.lower() not in ('.html','.htm')
        return resource in ('Picture','Logo','MainSectionPicture','Splash','Flowchart')
    return False


def xml_source_file(name):
    return Path(name).suffix.lower()=='.xml' and not opaque_companion(name)


def xml_file(name):
    return str(name).replace('\\','/') in XML_BINARY_FILES or xml_source_file(name)


def is_role_rights_file(name):
    parts=str(name).replace('\\','/').split('/')
    return len(parts)==4 and parts[0]=='Roles' and bool(parts[1]) and parts[-2:]==['Ext','Rights.xml']


def is_ws_definition(name):
    parts=str(name).replace('\\','/').split('/')
    return len(parts)==4 and parts[0]=='WSReferences' and bool(parts[1]) and parts[-2:]==['Ext','WSDefinition.xml']


@lru_cache(maxsize=1)
def collection_children():
    from crs_tools.metadata import metadata_structure
    return {Q+row['xml_name']:frozenset(Q+child['xml_name'] for child in row['collections'])
        for row in metadata_structure.classes().values() if row['collections']}


def collection_owners():return frozenset(collection_children())


def standalone_order(children):
    """Sort reference lists within their own sections of the whole resource."""
    profiles={'UsedItem':('Metadata',),'UnusedItem':('Metadata',),'PriorityItem':('Metadata','Priority')}
    ordered=list(children)
    for name,fields in profiles.items():
        slots=[index for index,child in enumerate(children) if child.tag==EXTERNAL+name]
        rows=[children[index] for index in slots]
        if not all(not row.attrib and not (row.text or '').strip() and
                   [field.tag for field in row]==[EXTERNAL+field for field in fields] and
                   all(field.text and not field.attrib and not len(field) and not (field.tail or '').strip() for field in row)
                   for row in rows):
            return children
        for index,row in zip(slots,sorted(rows,key=lambda item:tuple(field.text for field in item))):
            ordered[index]=row
    return ordered


def grouped_type_order(node,children,preserve=False):
    """Group simple type declarations by tag and keep trailing qualifiers in place."""
    if (node.attrib or preserve or (node.text or '').strip()
            or any((child.tail or '').strip() for child in children)):
        return children
    count=sum(child.tag in TYPE_DECLARATIONS for child in children)
    declarations=children[:count]
    qualifiers=children[count:]
    if (count<2 or not all(child.tag in TYPE_DECLARATIONS and not child.attrib and not len(child)
                           and (child.text or '').strip() for child in declarations)
            or not all(child.tag in TYPE_QUALIFIERS for child in qualifiers)):
        return children
    return sorted(declarations,key=lambda child:child.tag)+qualifiers


def property_state_order(children):
    states={index:child for index,child in enumerate(children) if child.tag==READABLE+'PropertyState'}
    names=[]
    for row in states.values():
        if (row.attrib or (row.text or '').strip()
                or [child.tag for child in row]!=[READABLE+'Property',READABLE+'State']
                or any(child.attrib or len(child) or not child.text or (child.tail or '').strip() for child in row)):
            return children
        names.append(row[0].text)
    if len(set(names))!=len(names):
        return children
    for index,row in zip(states,sorted(states.values(),key=lambda row:row[0].text)):
        children[index]=row
    return children


def form_type_order(node,children,preserve):
    return grouped_type_order(node,children,preserve) if node.tag==FORM+'Type' else children


def form_group_order(node,children,preserve):
    """Compare the two witnessed orders of the usual group's adjacent properties."""
    if (node.tag!=FORM+'UsualGroup' or set(node.attrib)!={'name','id'} or preserve
            or (node.text or '').strip() or any((child.tail or '').strip() for child in children)):
        return children
    format_tag,margin_tag = FORM+'Format',FORM+'ShowLeftMargin'
    properties = [(index,child) for index,child in enumerate(children) if child.tag in (format_tag,margin_tag)]
    if len(properties)!=2:
        return children
    (start,format_node),(end,margin) = properties
    if (end!=start+1 or format_node.tag!=format_tag or margin.tag!=margin_tag
            or format_node.attrib or margin.attrib or len(margin) or margin.text not in ('true','false')):
        return children
    return children[:start]+[margin,format_node]+children[end+1:]


def form_root_order(node,children):
    """Order named root slots, retaining every element within each slot."""
    if (node.tag!=FORM+'Form' or node.attrib!={'version':'2.21'}
            or (node.text or '').strip() or any((child.tail or '').strip() for child in children)):
        return children
    tags={child.tag for child in children}
    if len(tags)!=len(children) or not tags<=FORM_ROOT_ORDER.keys():
        return children
    return sorted(children,key=lambda child:FORM_ROOT_ORDER[child.tag])


def known_version(node):
    return node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}


def stage_form_order(text):
    """Use the compiler's XML order in its temporary copy of a managed form."""
    upper=text.upper()
    if '<!DOCTYPE' in upper or '<!ENTITY' in upper:
        raise ValueError('DOCTYPE/ENTITY is unsupported in compiler XML')
    root=ElementTree.fromstring(text)
    if root.tag!=FORM+'Form' or not known_version(root):return text
    if 'TypeSet' in text:
        moves={}
        pending=[(root,False)]
        while pending:
            node,preserve=pending.pop()
            mode=node.get(XML_SPACE)
            if mode is not None:preserve=mode=='preserve'
            children=list(node)
            for old,new in zip(children,form_type_order(node,children,preserve)):
                if old is not new:moves[old]=new
            pending.extend((child,preserve) for child in children)
        if moves:
            text=_stage_element_order(text,root,moves)
            root=ElementTree.fromstring(text)
    children=list(root)
    ordered=form_root_order(root,children)
    moves={old:new for old,new in zip(children,ordered) if old is not new}
    return _stage_element_order(text,root,moves) if moves else text


def stage_form_layout(path,raw):
    """Stage an equivalent managed form with the compiler's XML spelling."""
    if opaque_companion(path):
        return raw
    try:
        ordered=stage_form_order(raw.decode('utf-8')).encode('utf-8')
        root,scopes=xml_namespaces.parse(ordered.decode('utf-8-sig'))
    except (UnicodeError,ElementTree.ParseError):
        return raw
    if root.tag!=FORM+'Form' or not known_version(root):
        return raw
    staged=indent_element_containers(ordered,root,scopes=scopes)
    return staged if file_equal(path,raw,staged,document_form_defaults=False) else raw


def stage_form_source(path,raw):
    """Present a whole equivalent Form.xml in the spelling ibcmd recognises."""
    from crs_tools.compiler.form_standard_pictures import compiler_source

    raw=compiler_source(raw)
    if b'><' not in raw and b':Form' not in raw:
        return raw
    upper=raw.upper()
    if b'<!DOCTYPE' in upper or b'<!ENTITY' in upper:
        return raw
    parser=expat.ParserCreate(encoding='UTF-8',namespace_separator='}')
    parser.namespace_prefixes=True
    edits={}
    namespace_edits={}
    explicit_layout_fields=set()
    has_children=[]
    supported=False
    prefix=b''
    original_default=None
    form_namespace=FORM[1:-1].encode('utf-8')

    def default_attribute(offset,end):
        token=XML_START_TAG.match(raw,offset)
        return next((attr for attr in XML_ATTRIBUTE.finditer(raw,end,token.end()) if attr[1]==b'xmlns'),None)

    def opening(name,attributes):
        nonlocal supported,prefix,original_default
        offset=parser.CurrentByteIndex
        if not has_children:
            namespace,_,local=name.partition('}')
            tag,_,alias=local.partition('}')
            supported=namespace==FORM[1:-1] and tag=='Form' and attributes=={'version':'2.21'}
            if supported and alias:
                prefix=alias.encode('utf-8')+b':'
                namespace_edits[offset+1]=(offset+1+len(prefix),b'')
                end=offset+1+len(prefix)+len(b'Form')
                default=default_attribute(offset,end)
                quoted=b'"'+form_namespace+b'"'
                if default is None:
                    original_default=b'""'
                    namespace_edits[end]=(end,b' xmlns='+quoted)
                elif default[2][1:-1]!=form_namespace:
                    original_default=default[2]
                    namespace_edits[default.start(2)]=(default.end(2),quoted)
        else:
            has_children[-1]=True
            if supported and raw[offset-1:offset]==b'>':edits[offset]=(offset,b'\n')
            if len(has_children)==1 and prefix:
                namespace,_,local=name.partition('}')
                tag=local.partition('}')[0]
                if namespace==FORM[1:-1] and tag in ('WindowOpeningMode','Group'):
                    explicit_layout_fields.add(tag)
                if original_default is not None:
                    # Preserve the old namespace bindings within each child subtree.
                    end=XML_TAG_NAME.match(raw,offset).end()
                    if default_attribute(offset,end) is None:
                        namespace_edits[end]=(end,b' xmlns='+original_default)
        has_children.append(False)

    def closing(_name):
        offset=parser.CurrentByteIndex
        if has_children.pop() and supported and raw[offset-1:offset+2]==b'></':
            edits[offset]=(offset,b'\n')
        if not has_children and prefix and raw[offset:offset+2]==b'</':
            namespace_edits[offset+2]=(offset+2+len(prefix),b'')

    parser.StartElementHandler=opening
    parser.EndElementHandler=closing
    try:parser.Parse(raw,True)
    except expat.ExpatError:return raw
    if len(explicit_layout_fields)<2:edits.update(namespace_edits)
    if not edits:return raw
    pieces=[]
    previous=0
    for start,(end,replacement) in sorted(edits.items()):
        pieces.extend((raw[previous:start],replacement))
        previous=end
    pieces.append(raw[previous:])
    staged=b''.join(pieces)
    return staged if file_equal(path,raw,staged,document_form_defaults=False) else raw


def element_spans(raw,root,selected):
    """Find byte ranges for selected nodes of an already parsed UTF-8 document."""
    parser=expat.ParserCreate(encoding='UTF-8')
    nodes=iter(root.iter())
    frames=[]
    spans={}

    def start(_name,_attributes):
        frames.append((next(nodes),parser.CurrentByteIndex))

    def end(_name):
        node,offset=frames.pop()
        if node in selected:
            opening_end=XML_START_TAG.match(raw,offset).end()
            end=(opening_end if raw[opening_end-2:opening_end]==b'/>'
                 else raw.index(b'>',parser.CurrentByteIndex)+1)
            spans[node]=(offset,end)

    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.Parse(raw,True)
    return spans


def stage_xdto_type_prefixes(path, raw, root, scopes):
    """Use the verified WebService export spelling for equivalent XDTO types."""
    if len(root) != 1 or root[0].tag != Q+'WebService':
        return raw
    root_bindings = scopes.declarations[root]
    root_prefixes = {root_bindings[prefix]:prefix for prefix in reversed(XDTO_ROOT_PREFIXES)
                     if prefix in root_bindings}
    aliases = set()
    types = {}
    depths = {Q+'XDTOReturningValueType':6, Q+'XDTOValueType':8}
    for node in root[0].iter():
        value = (node.text or '').strip()
        if node.tag not in depths or node.attrib or len(node) or ':' not in value:
            continue
        prefix, _, _ = value.partition(':')
        try:
            uri, name = xml_qnames.xdto_type(value, scopes[node])
        except ValueError:
            return raw
        target = root_prefixes.get(uri)
        local = scopes.declarations[node]
        if target is None:
            target = f'd{depths[node.tag]}p1'
            if prefix == target and local.get(target) == uri:
                continue
            namespace = escape(uri, {'"':'&quot;'})
            declaration = (f' xmlns:{target}="{namespace}"'.encode('utf-8')
                           if local.get(target) != uri else b'')
        else:
            if prefix == target and target not in local:
                continue
            declaration = b''
        if prefix not in XDTO_ROOT_PREFIXES or prefix in local:
            aliases.add((prefix, uri))
        types[node] = (declaration, escape(target+':'+name).encode('utf-8'))
    if not types:
        return raw
    selected = {node:set(scopes.declarations[node].items()) & aliases for node in root.iter()}
    spans = element_spans(raw, root, types.keys() | {node for node, bindings in selected.items() if bindings})
    edits = []
    for node, (start, end) in spans.items():
        opening_end = XML_START_TAG.match(raw, start).end()
        prefixes = {prefix.encode('utf-8') for prefix, _ in selected[node]
                    if node is not root or prefix not in XDTO_ROOT_PREFIXES}
        tag = XML_PREFIX_DECLARATION.sub(lambda match: b'' if match[1] in prefixes else match[0],
                                       raw[start:opening_end])
        if node in types:
            closing_start = raw.rindex(b'</', opening_end, end)
            if b'<' in raw[opening_end:closing_start]:
                return raw
            declaration, value = types[node]
            edits.append((start, closing_start, tag[:-1]+declaration+b'>'+value))
        elif tag != raw[start:opening_end]:
            edits.append((start, opening_end, tag))
    parts = []
    cursor = 0
    for start, end, replacement in sorted(edits):
        parts.extend((raw[cursor:start], replacement))
        cursor = end
    parts.append(raw[cursor:])
    staged = b''.join(parts)
    try:
        return staged if file_equal(path, raw, staged, document_form_defaults=False) else raw
    except (ValueError, ElementTree.ParseError):
        return raw


def stage_stored_child_groups(path, raw, root):
    if len(root)!=1 or root[0].tag not in collection_children():
        return raw
    owner=root[0]
    groups=owner.findall(Q+'ChildObjects')
    if (len(groups)!=1 or groups[0].attrib or (groups[0].text or '').strip()
            or any(node.get(XML_SPACE)=='preserve' for node in (root,owner))):
        return raw
    from crs_tools.metadata import metadata_structure

    classes=metadata_structure.profile(owner.tag.removeprefix(Q))['collections']
    tags={Q+row['xml_name'] for row in classes if row['storage']=='stored_name'}
    children=[node for node in groups[0] if node.tag in tags]
    if any(node.attrib or len(node) or not (node.text or '').strip() or (node.tail or '').strip() for node in children):
        return raw
    order={tag:index for index,tag in enumerate(dict.fromkeys(node.tag for node in children))}
    ordered=sorted(children,key=lambda node:order[node.tag])
    if children==ordered:
        return raw
    staged=_stage_element_order(raw.decode('utf-8'),root,dict(zip(children,ordered))).encode('utf-8')
    return staged if file_equal(path,raw,staged) else raw


def stage_metadata_layout(path, raw, *, xdto_types=False, child_groups=False):
    """Reindent element-only metadata containers without rewriting their tags."""
    if (not path.endswith('.xml') or path.startswith('.ibcmd/') or b'MetaDataObject' not in raw
            or b'<!DOCTYPE' in raw.upper()):
        return raw
    try:
        root, scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    except (UnicodeError, ElementTree.ParseError):
        return raw
    if root.tag != Q+'MetaDataObject' or root.get('version') not in ('2.20', '2.21'):
        return raw
    if xdto_types:
        staged = stage_xdto_type_prefixes(path, raw, root, scopes)
        if staged != raw:
            raw = staged
            root, _ = xml_namespaces.parse(raw.decode('utf-8-sig'))
    if child_groups:
        staged=stage_stored_child_groups(path,raw,root)
        if staged!=raw:
            raw=staged
            root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
    staged = stage_integration_channel_layout(path, raw, root)
    if staged != raw:
        raw = staged
        root, _ = xml_namespaces.parse(raw.decode('utf-8-sig'))
    staged=indent_element_containers(raw,root)
    return staged if file_equal(path,raw,staged,document_form_defaults=False) else raw


def redundant_namespace_edits(raw,root,scopes,spans):
    """Only remove actual declarations whose binding is inherited unchanged."""
    for parent in root.iter():
        for node in parent:
            local=scopes.declarations[node]
            if not local:
                continue
            redundant={b'xmlns'+(b':'+prefix.encode('utf-8') if prefix else b'')
                       for prefix,uri in local.items() if scopes[parent].get(prefix)==uri}
            if not redundant:
                continue
            start=spans[node][0]
            begin=XML_TAG_NAME.match(raw,start).end()
            end=XML_START_TAG.match(raw,start).end()
            for attr in XML_ATTRIBUTE.finditer(raw,begin,end):
                if attr[1] in redundant:
                    left=attr.start()
                    while left>begin and raw[left-1] in b' \t\r\n':
                        left-=1
                    yield left,attr.end(),b''


def indent_element_containers(raw,root,*,scopes=None,selected=None):
    """Stage structural whitespace and, when requested, inherited bindings in one pass."""
    spans = element_spans(raw, root, set(root.iter()))
    edits = [] if scopes is None else list(redundant_namespace_edits(raw,root,scopes,spans))

    def indent(node, depth, preserve=False):
        preserve = node.get(XML_SPACE, 'preserve' if preserve else 'default') != 'default'
        if len(node) and not preserve and (selected is None or node in selected):
            start, end = spans[node]
            cursor = XML_START_TAG.match(raw, start).end()
            gaps = []
            for child in node:
                child_start, child_end = spans[child]
                gaps.append((cursor, child_start, depth+1))
                cursor = child_end
            gaps.append((cursor, raw.rindex(b'</', cursor, end), depth))
            if all(not raw[left:right].strip(b' \t\r\n') for left, right, _ in gaps):
                for left, right, level in gaps:
                    replacement = b'\r\n'+b'\t'*level
                    if raw[left:right] != replacement:
                        edits.append((left, right, replacement))
        for child in node:
            indent(child, depth+1, preserve)

    indent(root, 0)
    if not edits:
        return raw
    parts = []
    cursor = 0
    for start, end, replacement in sorted(edits):
        parts.extend((raw[cursor:start], replacement))
        cursor = end
    parts.append(raw[cursor:])
    return b''.join(parts)


def _stage_element_order(text,root,moves):
    raw=text.encode('utf-8')
    spans=element_spans(raw,root,moves)
    parts=[]
    offset=0
    for old,(start_at,end_at) in sorted(spans.items(),key=lambda item:item[1]):
        replacement_start,replacement_end=spans[moves[old]]
        parts.extend((raw[offset:start_at],raw[replacement_start:replacement_end]))
        offset=end_at
    parts.append(raw[offset:])
    return b''.join(parts).decode('utf-8')


def canonical(node,scopes=None,preserve=False,calculation_predefined=False,metadata_collections=False,
              indexes=False,containers=(),collection_tags=None,*,managed_form=False,document_form=False,wsdl_schema=False,
              literal_values=()):
    attributes=dict(node.attrib)
    mode=node.get(XML_SPACE)
    if mode is not None:preserve=mode=='preserve'
    text=node.text or ''
    if managed_form and node.tag==FORM+'MarkRequiredComplete' and not preserve and not attributes and not len(node):
        text={'0':'false','1':'true'}.get(text,text)
    if (len(node) or node.tag in containers or indexes and node.tag in {EXTERNAL+name for name in ('AdditionalIndexes','AdditionalIndex','IndexedFields','AdditionalFields')}) and not preserve and not text.strip():text=''
    lexical_namespaces=[]
    if scopes is not None:
        bindings=xml_namespaces.context(scopes,node)
        kind=attributes.get(xml_qnames.XSI+'type')
        if kind is not None:attributes[xml_qnames.XSI+'type']=xml_qnames.qname(kind,bindings)
        if wsdl_schema and node.tag.startswith(XSD_TAG):
            for name in attributes.keys() & WSDL_SCHEMA_QNAME_ATTRIBUTES:
                attributes[name]=xml_qnames.xdto_type(attributes[name],bindings)
        if node.tag in TYPE_DECLARATIONS:
            text=xml_type_text.canonical(xml_qnames.qname(text,bindings))
        elif node.tag in xml_qnames.XDTO_TYPES and text.strip():
            text=xml_qnames.xdto_type(text.strip(),bindings)
        elif attributes.get(xml_qnames.XSI+'type')==(xml_qnames.XSD,'QName'):
            text=xml_qnames.qname(text,bindings)
        elif node.tag==DCS_VALUE and attributes.get(xml_qnames.XSI+'type')==(UI,'Color'):
            prefix,separator,name=text.partition(':')
            if separator and bindings.get(prefix)==UI+'/style':
                text=(bindings[prefix],name)
        # Schema-specific values (for example style:NormalText) may also use
        # namespace prefixes. Keep their spelling and binding conservatively;
        # only known QName fields above are normalized to expanded names.
        lexical_values=list(attributes.values())
        if node not in literal_values:
            lexical_values.append(text)
        for value in lexical_values:
            if not isinstance(value,str):continue
            match=re.fullmatch(r'([^\W\d][\w.-]*):[^\W\d][\w.-]*',value,re.UNICODE)
            if match:lexical_namespaces.append((value,bindings.get(match[1])))
    ordered=list(node)
    if managed_form:
        ordered=form_type_order(node,ordered,preserve)
        ordered=form_group_order(node,ordered,preserve)
    if (node.tag==Q+'InternalInfo' and not preserve and not attributes and not text.strip()
            and not any((child.tail or '').strip() for child in ordered)):
        text=''
        ordered=property_state_order(ordered)
    if (node.tag==EXTERNAL+'StandaloneContent' and node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}
            and not preserve and not text.strip() and not any((child.tail or '').strip() for child in ordered)):
        text=''
        ordered=standalone_order(ordered)
    if (metadata_collections and node.tag==Q+'ChildObjects' and collection_tags is not None and not preserve
            and not attributes and not text.strip() and not any((child.tail or '').strip() for child in ordered)
            and all(child.tag in collection_tags and set(child.attrib)<={'uuid'} for child in ordered)):
        # Different metadata collections have independent positions. Designer
        # and ibcmd emit PaletteColor among different root collections; retain
        # the exact relative order of children inside each collection.
        ordered=sorted(ordered,key=lambda child:child.tag)
    # Help languages and HTML template pages are keyed by name. Designer sorts
    # both indexes even when ibcmd retains input order; page files stay exact.
    if (node.tag==EXTERNAL+'Help' and node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}
            and not preserve and not text.strip() and not any((child.tail or '').strip() for child in ordered)):
        names=[child.text for child in ordered]
        if (all(child.tag==EXTERNAL+'Page' and not child.attrib and not len(child) for child in ordered)
                and all(names) and len(set(names))==len(names)):
            ordered=sorted(ordered,key=lambda child:child.text)
    if (node.tag==EXTERNAL+'CommandInterface' and node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}
            and not preserve and not (node.text or '').strip() and len({child.tag for child in ordered})==len(ordered)):
        ordered=[child for child in ordered if not (child.tag in {EXTERNAL+name for name in COMMAND_SECTIONS}
            and not child.attrib and not len(child) and not (child.text or '').strip() and not (child.tail or '').strip())]
    if (metadata_collections and not preserve and node.tag in collection_owners() and set(node.attrib)=={'uuid'}
            and not (node.text or '').strip() and not any((child.tail or '').strip() for child in ordered)):
        ordered=[child for child in ordered if not (child.tag==Q+'ChildObjects' and not child.attrib
            and not len(child) and not (child.text or '').strip())]
    # Style items are named property assignments, not an ordered data table.
    # Both ibcmd and Designer print them in native-key order. Compare the
    # complete unique assignments; never reorder input or ignore values.
    if (node.tag==EXTERNAL+'Style' and node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}
            and not preserve and not (node.text or '').strip() and not any((child.tail or '').strip() for child in ordered)):
        names=[child.get('name') for child in ordered]
        if (all(child.tag==EXTERNAL+'Item' and set(child.attrib)=={'name'} for child in ordered)
                and all(names) and len(set(names))==len(names)):
            ordered=sorted(ordered,key=lambda child:child.get('name'))
    # Exchange-plan membership is keyed by Metadata; native output can reorder
    # the records. Compare every unique member and its registration flag.
    if node.tag==EXTERNAL+'ExchangePlanContent' and not preserve and exchange_members(node) is not None:
        ordered=sorted(ordered,key=lambda child:child[0].text)
    # Compare proven defaults without filling omissions before compilation.
    if node.tag==FORM+'Form' and node.get('version')=='2.21' and not preserve:
        defaults=(('AutoTitle','true'),)
        if (document_form and set(node.attrib)=={'version'} and not text
                and not any((child.tail or '').strip() for child in ordered)):
            defaults+=DOCUMENT_FORM_DEFAULTS
        for name,value in defaults:
            fields=[child for child in ordered if child.tag==FORM+name]
            if len(fields)!=1:continue
            field=fields[0]
            if not field.attrib and not len(field) and field.text==value and not (field.tail or '').strip():
                ordered.remove(field)
    if calculation_predefined and node.tag==PREDEF+'Item' and not preserve:
        # Designer accepts either order of these named sections and emits
        # Base/Leading/Displaced; ibcmd emits Displaced/Base/Leading. Preserve
        # item order, every row within each section, and all other properties.
        slots=[i for i,child in enumerate(ordered) if child.tag in {PREDEF+name for name in ('Base','Leading','Displaced')}]
        sections=[ordered[i] for i in slots]
        if len({child.tag for child in sections})!=len(sections):raise ValueError('Duplicate predefined calculation section')
        for i,child in zip(slots,sorted(sections,key=lambda child:child.tag)):ordered[i]=child
    children=[]
    for child in ordered:
        tail=child.tail or ''
        tags=(collection_children().get(node.tag) if metadata_collections and set(node.attrib)=={'uuid'} and child.tag==Q+'ChildObjects' else None)
        value=canonical(child,scopes,preserve,calculation_predefined,metadata_collections,indexes,
                        containers,tags,managed_form=managed_form,wsdl_schema=wsdl_schema,literal_values=literal_values)
        children.append([value,tail if preserve or tail.strip() else ''])
    return [node.tag,attributes,text,children,sorted(lexical_namespaces)]


def role_object_order(root,scopes):
    """Sort whole blocks only in the known role envelope with unique names."""
    if (root.tag!=ROLES+'Rights' or root.get('version') not in ('2.20','2.21')
            or set(root.attrib)!={'version',xml_qnames.XSI+'type'} or (root.text or '').strip()
            or xml_qnames.qname(root.get(xml_qnames.XSI+'type'),xml_namespaces.context(scopes,root))!=(ROLES[1:-1],'Rights')
            or any((child.tail or '').strip() for child in root)):
        return
    flags=('setForNewObjects','setForAttributesByDefault','independentRightsOfChildObjects')
    if ([node.tag for node in root[:3]]!=[ROLES+flag for flag in flags]
            or any(node.attrib or len(node) or node.text not in ('false','true') for node in root[:3])):
        return
    objects={}
    for row in root[3:]:
        if row.tag!=ROLES+'object':break
        if (row.attrib or (row.text or '').strip() or len(row)<2 or row[0].tag!=ROLES+'name'
                or any(child.tag!=ROLES+'right' for child in row[1:]) or any((child.tail or '').strip() for child in row)):
            return
        name=row[0]
        key=(name.text or '').casefold()
        if name.attrib or len(name) or not key or name.text!=name.text.strip() or key in objects:
            return
        objects[key]=row
    end=3+len(objects)
    if all(child.tag==ROLES+'restrictionTemplate' for child in root[end:]):
        root[3:end]=[objects[name] for name in sorted(objects)]


def adjacent_scalars(fields,left,right):
    pair=[index for index,child in enumerate(fields) if child.tag in (left,right)]
    if len(pair)!=2 or pair[1]!=pair[0]+1:
        return None
    first,second=(fields[index] for index in pair)
    if {first.tag,second.tag}=={left,right} and all(
            not node.attrib and not len(node) and not (node.tail or '').strip() for node in (first,second)):
        return pair[0],first,second
    return None


def adopted_document_form_order(root):
    """Direct export and the restored form assignment straddle an empty register list."""
    doc=root[0]
    fields=doc.find(Q+'Properties')
    if (fields is None or fields.findtext(Q+'ObjectBelonging')!='Adopted'
            or any(node.get('{http://www.w3.org/XML/1998/namespace}space')=='preserve' for node in (root,doc,fields))):
        return
    pair=adjacent_scalars(fields,Q+'DefaultObjectForm',Q+'RegisterRecords')
    if pair:
        position,first,second=pair
        if first.tag==Q+'DefaultObjectForm' and not second.text:
            fields[position:position+2]=[second,first]


def integration_channel_pairs(root):
    """Find adjacent, independent channel scalars in either verified order."""
    if root.tag!=Q+'MetaDataObject' or len(root)!=1 or root[0].tag!=Q+'IntegrationService':return
    handler,direction=(Q+name for name in ('ReceiveMessageProcessing','MessageDirection'))
    for fields in root[0].findall(f'{Q}ChildObjects/{Q}IntegrationServiceChannel/{Q}Properties'):
        pair=adjacent_scalars(fields,handler,direction)
        if pair:
            yield fields,*pair


def integration_channel_property_order(root):
    """The schema and ibcmd export put these two channel scalars in opposite order."""
    for fields,position,first,second in integration_channel_pairs(root):
        if first.tag==Q+'MessageDirection':
            fields[position:position+2]=[second,first]


def stage_integration_channel_layout(path, raw, root):
    pairs=[(first,second) for _,_,first,second in integration_channel_pairs(root)]
    if not pairs:
        return raw
    spans=element_spans(raw,root,{node for pair in pairs for node in pair})
    parts=[]
    cursor=0
    for first,second in pairs:
        start,first_end=spans[first]
        second_start,end=spans[second]
        handler,direction=(first,second) if first.tag==Q+'ReceiveMessageProcessing' else (second,first)
        handler_start,handler_end=spans[handler]
        opening_end=XML_START_TAG.match(raw,handler_start).end()
        handler_xml=raw[handler_start:handler_end]
        if raw[opening_end:handler_end].startswith(b'</'):
            handler_xml=raw[handler_start:opening_end-1]+b'/>'
        direction_start,direction_end=spans[direction]
        parts.extend((raw[cursor:start],raw[direction_start:direction_end],raw[first_end:second_start],handler_xml))
        cursor=end
    parts.append(raw[cursor:])
    staged=b''.join(parts)
    return staged if staged!=raw and file_equal(path,raw,staged,document_form_defaults=False) else raw


def optional_predefined_section(parent, name):
    sections = parent.findall(PREDEF+name)
    if len(sections) != 1 or sections[0].attrib:
        return None
    section = sections[0]
    if (section.text or '').strip() or any((child.tail or '').strip() for child in section):
        return None
    if not len(section):
        parent.remove(section)
        return None
    return section


def predefined_account_empty_sections(root):
    """Normalize only the empty collections of complete account items."""
    pending = list(root)
    while pending:
        item = pending.pop()
        if (item.tag != PREDEF+'Item' or set(item.attrib) != {'id'} or (item.text or '').strip()
                or any((child.tail or '').strip() for child in item)):
            continue
        optional_predefined_section(item, 'AccountingFlags')
        dimensions = optional_predefined_section(item, 'ExtDimensionTypes')
        if dimensions is not None:
            for entry in dimensions:
                if (entry.tag == PREDEF+'ExtDimensionType' and set(entry.attrib) == {'name'}
                        and not (entry.text or '').strip() and not any((child.tail or '').strip() for child in entry)):
                    optional_predefined_section(entry, 'AccountingFlags')
        children = item.findall(PREDEF+'ChildItems')
        if len(children) == 1 and not children[0].attrib and not (children[0].text or '').strip():
            pending.extend(children[0])


def standard_table_filter_defaults(root, owner):
    """Designer prints a nil filter for standard tables that ibcmd omits."""
    from crs_tools.metadata.forms import native_form_bindings

    collections=native_form_bindings.owners()[owner]['standard_collections']
    paths={'Object.'+name for name in collections}
    for table in root.iter(FORM+'Table'):
        filters=table.findall(FORM+'RowFilter')
        if table.findtext(FORM+'DataPath') not in paths or len(filters)!=1:
            continue
        node=filters[0]
        if (node.attrib=={xml_qnames.XSI+'nil':'true'} and not len(node)
                and not (node.text or '').strip() and not (node.tail or '').strip()):
            table.remove(node)


def spreadsheet_has_format_references(root):
    return any(node.text!='0' or node.attrib or len(node)
               for tag in ('formatIndex','defaultFormatIndex','f') for node in root.iter(SPREADSHEET+tag))


def spreadsheet_empty_row(root):
    """Designer materializes this placeholder for an otherwise empty unformatted sheet."""
    rows = root.findall(SPREADSHEET+'rowsItem')
    if (root.tag!=SPREADSHEET+'document' or root.attrib or len(rows)!=1
            or root.find(SPREADSHEET+'format') is not None or spreadsheet_has_format_references(root)):
        return
    item = rows[0]
    if [node.tag for node in item]!=[SPREADSHEET+'index',SPREADSHEET+'row']:
        return
    index, row = item
    if len(index) or index.text!='0' or [node.tag for node in row]!=[SPREADSHEET+'empty']:
        return
    empty = row[0]
    if (len(empty) or empty.text!='true' or (item.text or '').strip() or (row.text or '').strip()
            or any(node.attrib or (node.tail or '').strip() for node in item.iter())):
        return
    root.remove(item)


def webservice_package_order(root, scopes):
    """Compare XDTO references and namespaces as separate ordered native lists."""
    service = root[0]
    properties = service.find(Q+'Properties')
    packages = service.findall(Q+'Properties/'+Q+'XDTOPackages')
    if len(packages) != 1:
        return ()
    package_list = packages[0]
    typed = {item: xml_qnames.package_item_value(item, scopes) for item in package_list}
    literals = {value for value, kind in typed.values() if kind == (xml_qnames.XSD, 'string')}
    if (package_list.attrib or (package_list.text or '').strip()
            or any(node.get(XML_SPACE) == 'preserve' for node in (root, service, properties))
            or any((item.tail or '').strip() or item.attrib for item in package_list)):
        return literals
    if all(kind in xml_qnames.XDTO_PACKAGE_TYPES for _, kind in typed.values()):
        package_list[:] = sorted(package_list, key=lambda item: typed[item][1] == (xml_qnames.XSD, 'string'))
    return literals


def document(text,*,document_form=False,standard_filter_owner=None,role_rights=False,ws_definition=False,
             spreadsheet_template=False):
    """Compare XML structure and QName values using their actual namespaces."""
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():raise ValueError('DOCTYPE/ENTITY is unsupported in compiler XML')
    root,scopes=xml_namespaces.parse(text)
    if spreadsheet_template:spreadsheet_empty_row(root)
    if ws_definition and root.tag!=WSDL+'definitions':raise ValueError('Expected a WSDL definition')
    kind=root.get(xml_qnames.XSI+'type')
    predefined_kind=(xml_qnames.qname(kind,xml_namespaces.context(scopes,root))
                     if root.tag==PREDEF+'PredefinedData' and kind is not None else None)
    calculation=predefined_kind==(PREDEF[1:-1],'CalculationTypePredefinedItems')
    if (predefined_kind==(PREDEF[1:-1],'ChartOfAccountsPredefinedItems') and root.get('version')=='2.21'
            and set(root.attrib)=={'version',xml_qnames.XSI+'type'} and not (root.text or '').strip()
            and not any((child.tail or '').strip() for child in root)):
        predefined_account_empty_sections(root)
    known=known_version(root)
    if known:integration_channel_property_order(root)
    literal_values=()
    if known and root.tag==Q+'MetaDataObject' and len(root)==1 and root[0].tag==Q+'WebService':
        literal_values=webservice_package_order(root,scopes)
    if known and root.tag==Q+'MetaDataObject' and len(root)==1 and root[0].tag==Q+'FilterCriterion':
        properties=root[0].find(Q+'Properties')
        types=None if properties is None else properties.find(Q+'Type')
        if types is not None:
            preserve=any(node.get('{http://www.w3.org/XML/1998/namespace}space')=='preserve'
                         for node in (root,root[0],properties))
            types[:]=grouped_type_order(types,list(types),preserve)
    if known and root.tag==Q+'MetaDataObject' and len(root)==1 and root[0].tag in (Q+'Catalog', Q+'Document'):
        from crs_tools.compiler import owner_type_links
        owner_type_links.normalize_xml(root[0])
        if root[0].tag==Q+'Document':
            adopted_document_form_order(root)
    containers=({'ExchangePlanContent':('ExchangePlanContent',),'HomePageWorkArea':('HomePageWorkArea','Column'),
        'CommandInterface':('CommandInterface',*COMMAND_SECTIONS)}
        .get(root.tag.removeprefix(EXTERNAL),()) if known and root.tag.startswith(EXTERNAL) else ())
    containers={EXTERNAL+name for name in containers}
    if (root.tag==PREDEF+'PredefinedData' and root.get('version') in ('2.20','2.21')
            and set(root.attrib)<={'version',xml_qnames.XSI+'type'}):containers.add(root.tag)
    managed_form=known and root.tag==FORM+'Form'
    if managed_form:root[:]=form_root_order(root,list(root))
    if managed_form and standard_filter_owner is not None and root.get('version')=='2.21':
        standard_table_filter_defaults(root,standard_filter_owner)
    if role_rights:role_object_order(root,scopes)
    return canonical(root,scopes,calculation_predefined=calculation,
        metadata_collections=known and root.tag==Q+'MetaDataObject',indexes=known and root.tag==EXTERNAL+'AdditionalIndexes',
        containers=containers,managed_form=managed_form,document_form=document_form,wsdl_schema=ws_definition,
        literal_values=literal_values)


def file_document(name,raw,*,document_form_defaults=True):
    """Known textual .bin resources are XML; arbitrary .bin payloads remain opaque."""
    path=str(name).replace('\\','/')
    parts=path.split('/')
    managed_form_path=(len(parts)==6 and parts[1] and parts[2]=='Forms'
                       and parts[3] and parts[-2:]==['Ext','Form.xml'])
    document_form=document_form_defaults and managed_form_path and parts[0]=='Documents'
    filter_owner=({'ChartsOfCalculationTypes':'ChartOfCalculationTypes','ChartsOfAccounts':'ChartOfAccounts'}.get(parts[0])
                  if managed_form_path else None)
    result=document(raw.decode('utf-8-sig').replace('\r\n','\n'),document_form=document_form,
                    standard_filter_owner=filter_owner,role_rights=is_role_rights_file(path),
                    ws_definition=is_ws_definition(path),spreadsheet_template=parts[-2:]==['Ext','Template.xml'])
    expected=XML_BINARY_FILES.get(path)
    if expected is not None and (result[0]!=expected or result[1].get('version') not in ('2.20','2.21')):
        raise ValueError('Unexpected XML format in resource: '+str(name))
    if expected==EXTERNAL+'StandaloneContent' and set(result[1])=={'version'}:
        # ibcmd can emit either supported envelope for the same native record.
        result[1]['version']='2.20'
    return result


def exchange_members(node):
    """Return recording modes from the known complete Content.xml layout."""
    if (node.tag!=EXTERNAL+'ExchangePlanContent' or node.get('version') not in ('2.20','2.21')
            or set(node.attrib)!={'version'} or (node.text or '').strip()):
        return None
    result={}
    for child in node:
        if (child.tag!=EXTERNAL+'Item' or child.attrib or (child.text or '').strip() or (child.tail or '').strip()
                or [row.tag for row in child]!=[EXTERNAL+'Metadata',EXTERNAL+'AutoRecord']
                or any(row.attrib or len(row) or (row.tail or '').strip() for row in child)):
            return None
        name,mode=(row.text for row in child)
        if not name or name in result or mode not in ('Allow','Deny','Auto'):return None
        result[name]=mode
    return result


def changed_form_sections(path, original, target, sections):
    """Compare complete form XML sections using the caller's native slot names."""
    before, after = ({node[0]:node for node,_ in file_document(path,raw)[3]} for raw in (original,target))
    return {slot for slot,name in sections.items() if before.get(FORM+name)!=after.get(FORM+name)}


def file_equal(name,before,after,*,document_form_defaults=True):
    """Share content equality across planning, CF assembly and reverse checks.

    Raw fingerprints remain separate mutation guards. Opaque binary contents,
    text spaces, XML leaf values and ordered rows remain strict. The known
    StandaloneConfigurationContent.bin is XML despite its extension.
    """
    if before==after:return True
    if before is None or after is None or opaque_companion(name):return False
    suffix=Path(name).suffix.lower()
    if suffix in ('.html','.htm'):
        def html(raw):
            raw=raw.replace(b'\r\n',b'\n')
            relative='/'+str(name).replace('\\','/')
            if any(marker in relative and '/' not in relative.split(marker,1)[1] for marker in ('/Ext/Help/','/Ext/Template/')):
                # Designer adds this fixed declaration to help/template pages.
                # Compare all actual HTML bytes, including any other doctype.
                raw=raw.removeprefix(b'\xef\xbb\xbf')
                if raw.startswith(HELP_DOCTYPE):raw=raw[len(HELP_DOCTYPE):]
            if '/Ext/Template/' in relative and '/' not in relative.split('/Ext/Template/',1)[1]:raw=template_page(raw)
            return raw
        return html(before)==html(after)
    if xml_file(name):
        return (file_document(name,before,document_form_defaults=document_form_defaults)
                ==file_document(name,after,document_form_defaults=document_form_defaults))
    if suffix not in ('.xml','.bsl','.txt'):return False
    left=before.decode('utf-8-sig').replace('\r\n','\n')
    right=after.decode('utf-8-sig').replace('\r\n','\n')
    return left==right


def stored_reorders(name,before,after,tags):
    """Return old and new names when only whole stored lists are permuted."""
    original=file_document(name,before);target=file_document(name,after)
    if any(doc[0]!=Q+'MetaDataObject' or len(doc[3])!=1 for doc in (original,target)):return {}
    collections=[]
    for doc in (original,target):
        (owner,_),=doc[3]
        children=[node[3] for node,_ in owner[3] if node[0]==Q+'ChildObjects']
        if len(children)!=1:return {}
        collections.extend(children)
    old,new=collections
    changes={}
    for tag in tags:
        slots=[i for i,(node,_) in enumerate(old) if node[0]==tag]
        left=[old[i] for i in slots];right=[entry for entry in new if entry[0][0]==tag]
        if left==right:continue
        if any(node[1] or not node[2] or node[3] or tail for node,tail in left+right):return {}
        previous={entry[0][2]:entry for entry in left}
        current={entry[0][2]:entry for entry in right}
        if len(previous)!=len(left) or len(current)!=len(right) or previous!=current:return {}
        changes[tag]=([node[2] for node,_ in left],[node[2] for node,_ in right])
        for i,entry in zip(slots,right):old[i]=entry
    return changes if original==target else {}


def name_value(node):
    if node is None or node.attrib or len(node) or not re.fullmatch(r'[^\W\d]\w{0,79}', node.text or '', re.UNICODE):
        raise ValueError('Invalid metadata Name')
    return node.text
