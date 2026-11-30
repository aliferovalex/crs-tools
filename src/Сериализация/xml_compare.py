"""Compare complete XML trees and validate metadata names."""
import re
from pathlib import Path
from functools import lru_cache
from html.parser import HTMLParser
from xml.etree import ElementTree
from xml.parsers import expat
import xml_namespaces
import xml_qnames
import xml_type_text

Q = '{' + xml_namespaces.MD + '}'
PREDEF='{http://v8.1c.ru/8.3/xcf/predef}'
FORM='{http://v8.1c.ru/8.3/xcf/logform}'
EXTERNAL='{http://v8.1c.ru/8.3/xcf/extrnprops}'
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
    'CommandBarLocation','VerticalScroll','ScalingMode','ConversationsRepresentation','MobileDeviceCommandBarContent',
    'CommandSet','ShowTitle','ShowCloseButton','CollapseItemsByImportanceVariant','CreateButtonsGroupTitle','WindowViewMode',
    'ShowCommandBar','AutoTime','UsePostingMode','RepostOnWrite','UseForFoldersAndItems','ReportResult','DetailsData',
    'ReportFormType','VariantAppearance','AutoShowState','CustomSettingsFolder','ReportResultViewMode',
    'ViewModeApplicationOnSetReportResult','GroupList','Scale','AutoCommandBar','Events','ChildItems','Attributes',
    'Commands','Parameters','CommandInterface',
))}
XML_START_TAG=re.compile(rb"""<(?:[^<>"']|"[^"]*"|'[^']*')*>""")
COMMAND_SECTIONS=('CommandsVisibility','CommandsPlacement','CommandsOrder','SubsystemsVisibility','SubsystemsOrder','GroupsOrder')
XML_BINARY_FILES={'Ext/StandaloneConfigurationContent.bin':EXTERNAL+'StandaloneContent'}
HELP_DOCTYPE=b'<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN">'
TEMPLATE_FILES='8eb4fad1-1fa6-403e-970f-2c12dbb43e23_files/'
HTML_ATTRIBUTE=re.compile(r'''\s+([^\s/=>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?''')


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


def xml_file(name):
    return str(name).replace('\\','/') in XML_BINARY_FILES or Path(name).suffix.lower()=='.xml'


@lru_cache(maxsize=1)
def collection_children():
    import metadata_structure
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


def form_type_order(node,children,preserve):
    """Group simple type declarations by tag and keep trailing qualifiers in place."""
    if (node.tag!=FORM+'Type' or node.attrib or preserve or (node.text or '').strip()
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


def _stage_element_order(text,root,moves):
    # ElementTree supplies the same eligibility rules as the comparator.
    # Expat supplies UTF-8 offsets without re-rendering namespaces or text.
    raw=text.encode('utf-8')
    parser=expat.ParserCreate(encoding='UTF-8')
    nodes=iter(root.iter())
    frames=[]
    spans={}

    def start(_name,_attributes):
        frames.append((next(nodes),parser.CurrentByteIndex))

    def end(_name):
        node,offset=frames.pop()
        if node in moves:
            opening_end=XML_START_TAG.match(raw,offset).end()
            end=(opening_end if raw[opening_end-2:opening_end]==b'/>'
                 else raw.index(b'>',parser.CurrentByteIndex)+1)
            spans[node]=(offset,end)

    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.Parse(raw,True)
    parts=[]
    offset=0
    for old,(start_at,end_at) in sorted(spans.items(),key=lambda item:item[1]):
        replacement_start,replacement_end=spans[moves[old]]
        parts.extend((raw[offset:start_at],raw[replacement_start:replacement_end]))
        offset=end_at
    parts.append(raw[offset:])
    return b''.join(parts).decode('utf-8')


def canonical(node,scopes=None,preserve=False,calculation_predefined=False,metadata_collections=False,
              indexes=False,containers=(),collection_tags=None,*,managed_form=False,document_form=False):
    attributes=dict(node.attrib)
    mode=node.get(XML_SPACE)
    if mode is not None:preserve=mode=='preserve'
    text=node.text or ''
    if (len(node) or node.tag in containers or indexes and node.tag in {EXTERNAL+name for name in ('AdditionalIndexes','AdditionalIndex','IndexedFields','AdditionalFields')}) and not preserve and not text.strip():text=''
    lexical_namespaces=[]
    if scopes is not None:
        bindings=xml_namespaces.context(scopes,node)
        kind=attributes.get(xml_qnames.XSI+'type')
        if kind is not None:attributes[xml_qnames.XSI+'type']=xml_qnames.qname(kind,bindings)
        if node.tag in TYPE_DECLARATIONS:
            text=xml_type_text.canonical(xml_qnames.qname(text,bindings))
        elif attributes.get(xml_qnames.XSI+'type')==(xml_qnames.XSD,'QName'):
            text=xml_qnames.qname(text,bindings)
        # Schema-specific values (for example style:NormalText) may also use
        # namespace prefixes. Keep their spelling and binding conservatively;
        # only known QName fields above are normalized to expanded names.
        for value in [text,*attributes.values()]:
            if not isinstance(value,str):continue
            match=re.fullmatch(r'([^\W\d][\w.-]*):[^\W\d][\w.-]*',value,re.UNICODE)
            if match:lexical_namespaces.append((value,bindings.get(match[1])))
    ordered=list(node)
    if managed_form:ordered=form_type_order(node,ordered,preserve)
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
    if (node.tag==EXTERNAL+'ExchangePlanContent' and node.get('version') in ('2.20','2.21') and set(node.attrib)=={'version'}
            and not preserve and not text.strip() and not any((child.tail or '').strip() for child in ordered)):
        def member(child):
            if child.tag!=EXTERNAL+'Item' or child.attrib or (child.text or '').strip():return None
            if [row.tag for row in child]!=[EXTERNAL+'Metadata',EXTERNAL+'AutoRecord']:return None
            if any(row.attrib or len(row) or (row.tail or '').strip() for row in child):return None
            return child[0].text if child[0].text and child[1].text in ('Allow','Deny','Auto') else None
        names=[member(child) for child in ordered]
        if all(names) and len(names)==len(set(names)):ordered=sorted(ordered,key=lambda child:child[0].text)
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
                        containers,tags,managed_form=managed_form)
        children.append([value,tail if preserve or tail.strip() else ''])
    return [node.tag,attributes,text,children,sorted(lexical_namespaces)]


def document(text,*,document_form=False):
    """Compare XML structure and QName values using their actual namespaces."""
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():raise ValueError('DOCTYPE/ENTITY is unsupported in compiler XML')
    root,scopes=xml_namespaces.parse(text)
    kind=root.get(xml_qnames.XSI+'type')
    calculation=(root.tag==PREDEF+'PredefinedData' and kind is not None
                 and xml_qnames.qname(kind,xml_namespaces.context(scopes,root))==(PREDEF[1:-1],'CalculationTypePredefinedItems'))
    known=known_version(root)
    containers=({'ExchangePlanContent':('ExchangePlanContent',),'HomePageWorkArea':('HomePageWorkArea','Column'),
        'CommandInterface':('CommandInterface',*COMMAND_SECTIONS)}
        .get(root.tag.removeprefix(EXTERNAL),()) if known and root.tag.startswith(EXTERNAL) else ())
    containers={EXTERNAL+name for name in containers}
    if (root.tag==PREDEF+'PredefinedData' and root.get('version') in ('2.20','2.21')
            and set(root.attrib)<={'version',xml_qnames.XSI+'type'}):containers.add(root.tag)
    managed_form=known and root.tag==FORM+'Form'
    if managed_form:root[:]=form_root_order(root,list(root))
    return canonical(root,scopes,calculation_predefined=calculation,
        metadata_collections=known and root.tag==Q+'MetaDataObject',indexes=known and root.tag==EXTERNAL+'AdditionalIndexes',
        containers=containers,managed_form=managed_form,document_form=document_form)


def file_document(name,raw,*,document_form_defaults=True):
    """Known textual .bin resources are XML; arbitrary .bin payloads remain opaque."""
    path=str(name).replace('\\','/')
    parts=path.split('/')
    document_form=(document_form_defaults and len(parts)==6 and parts[0]=='Documents'
                   and parts[1] and parts[2]=='Forms' and parts[3] and parts[-2:]==['Ext','Form.xml'])
    result=document(raw.decode('utf-8-sig').replace('\r\n','\n'),document_form=document_form)
    expected=XML_BINARY_FILES.get(path)
    if expected is not None and (result[0]!=expected or result[1].get('version') not in ('2.20','2.21')):
        raise ValueError('Unexpected XML format in resource: '+str(name))
    if expected==EXTERNAL+'StandaloneContent' and set(result[1])=={'version'}:
        # ibcmd can emit either supported envelope for the same native record.
        result[1]['version']='2.20'
    return result


def file_equal(name,before,after,*,document_form_defaults=True):
    """Share content equality across planning, CF assembly and reverse checks.

    Raw fingerprints remain separate mutation guards. Opaque binary contents,
    text spaces, XML leaf values and ordered rows remain strict. The known
    StandaloneConfigurationContent.bin is XML despite its extension.
    """
    if before==after:return True
    if before is None or after is None:return False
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
