"""Read measured legacy managed-form layouts through stock ibcmd-rs."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json
import re
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import export_coverage
import form_visual_settings
import form_conditional_appearance
import form_layout_properties
from form_layout_properties import AUTOFILL_HINT, TEXT_INPUT_MODE, TIME_CHOICE_MODE, control_identity
import form_standard_pictures
import module_asset_export
import native_collections
import native_form_reader as forms
import native_metadata as native
import platform_profiles
import repository_cache
import resource_limits as limits
import xml_compare
import xml_namespaces


ROOT = form_layout_properties.ROOT
FIELD_CLASS = form_layout_properties.FIELD_CLASS
TABLE_CLASS = form_layout_properties.TABLE_CLASS
GROUP_CLASS = form_layout_properties.GROUP_CLASS
BUTTON_CLASS = form_layout_properties.BUTTON_CLASS
DECORATION_CLASS = '3d3cb80c-508b-41fa-8a18-680cdf5f1712'
DECORATION_KINDS = {'0':('LabelDecoration','5'),'1':('PictureDecoration','6')}
LAYOUT_PATH = '/Ext/Form.xml'
MODULE_PATH = '/Ext/Form/Module.bsl'
FAILED_LAYOUT = 'source.form.layout-8-5-1 unsupported'
CHILDREN = forms.Q+'ChildItems'
DCS_SETTINGS = form_conditional_appearance.SETTINGS
PALETTE = 'http://v8.1c.ru/8.1/data/ui/colors/palette'
STYLE = 'http://v8.1c.ru/8.1/data/ui/style'
READABLE = '{'+xml_namespaces.READABLE+'}'
ROOT_EVENT_ALIASES = {'14e2ecfe-38f1-402c-8107-44c13851e739':'OnReopenFromOtherServer'}
CHART_VALUE_EDIT = 'b62a217b-7727-40c9-9651-3773fdcd8360'
PLANNER_EVENTS = {
    '182ec253-1e88-4cf8-a120-a036f526aa47':'TimeScaleItemClick',
    '2c8ad9e0-53f0-406d-9c8b-460f6cb6fd74':'BeforeCreate',
    '42e99a57-7fb6-4457-a5c9-7087fb362737':'InsideDragCheck',
    '53d8653f-e73c-44f4-957c-0ecc97f3ed89':'DimensionItemClick',
    '5e6c8466-44d0-4fd0-8d87-ac749c16ff60':'OnCurrentRepresentationPeriodChange',
    '68fc3ed6-a517-4843-a7a4-473cf4e27209':'OnEditEnd',
    '6c3798f2-424e-47d8-bd3a-41c7864ac414':'WrappedTimeScaleHeaderClick',
    '6f758c30-b414-4949-a236-584bccb0102a':'BeforeDelete',
    '82f5f464-5aa5-4efc-9813-51432c74ff8e':'BeforeStartEdit',
    'b34abb58-ee89-4119-945c-6432e9ef04a9':'CommandGenerateProcessing',
    'b56fa930-855b-4e67-a87c-8ea917d1dfab':'BeforeStartQuickEdit',
    'fd4c4b83-6102-4e5e-a62d-0c75b5479991':'PlannerActionClick',
}
VISIBILITY_FLAGS = {'{"B",0}':'false','{"B",1}':'true'}
STANDALONE_SEARCH_CLASS = 'c5259a1d-518a-4afd-b98d-0176027e4feb'
EDIT_LIST_COMMAND = 'ef1f648a-27f6-46f1-bd7b-9f8c00775ba7'
SCALE_VARIANTS = {'0':None,'3':'NormalIfPossible'}
UNRESOLVED_REFERENCE = re.compile(r'(?:^|/)[01]:[0-9a-fA-F-]{36}(?:/|$)')
TABLE_DEFAULTS = {15:'{"U"}',16:'{"N",0}',19:'{"S",""}'}
TABLE70_EXCLUDED_COMMANDS = {
    '0ae4bea5-23be-42a7-b69e-97b11b29c453':'Copy',
    '0f8d6d98-2f8b-405a-b8b3-0538e9d95da5':'Create',
    'a2f737a8-0114-4e86-a214-45e5c213fa65':'SetDeletionMark',
    'b41f5bbc-ba5d-4888-8cd1-db246a371418':'Change',
}
VISIBLE_DEFAULTS = form_layout_properties.VISIBLE_DEFAULTS
GUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
GROUP_KINDS = ('CommandBar','Popup','ColumnGroup','Pages','Page','UsualGroup','ButtonGroup')
GROUP_BAG_DEFAULTS = {('UsualGroup','35',39):('38',(0,0,0)),('Page','20',22):('22',(0,2))}
COLUMN_GROUP_V4 = (
    '4','2','1','1','3','{4,0,{0},"",-1,-1,1,0,""}','{4,4,{0},4}',
    '{0}','{"Pattern"}','""','{1,0}','0','1','2','2',
)
INPUT_OPTIONS = {
    60:(TEXT_INPUT_MODE,{'0':None,'2':'DigitsAndPunctuation','3':'URL','4':'Email','5':'PhoneNumber','6':'Digits'}),
    63:(AUTOFILL_HINT,{'0':None,'1':'FullName','16':'Email'}),
    70:(TIME_CHOICE_MODE,{'0':None,'6':'Interval15Minutes'}),
}
TITLE_LOCATIONS = form_layout_properties.TITLE_LOCATIONS
TABLE_REQUIRED_MARKS = form_layout_properties.TABLE_REQUIRED_MARKS
TABLE_SEARCH = (
    ('SearchStringAddition','СтрокаПоиска'),
    ('ViewStatusAddition','СостояниеПросмотра'),
    ('SearchControlAddition','УправлениеПоиском'),
)
AFTER_COMMAND_SET = frozenset(forms.Q+name for name in (
    'ViewStatusLocation','ShowCommandBar','MobileDeviceTableType','CellHyperlinksRepresentation','AutoRefresh',
    'AutoRefreshPeriod','Period','ChoiceFoldersAndItems','RestoreCurrentRow','TopLevelParent','ShowRoot',
    'AllowRootChoice','UpdateOnDataChange','AllowGettingCurrentRowURL','ContextMenu','AutoCommandBar',
    'ExtendedTooltip','SearchStringAddition','ViewStatusAddition','SearchControlAddition','Events','ChildItems',
))


@dataclass(frozen=True)
class Control:
    identity: tuple
    kind: str = ''
    children: tuple = None
    decorations: tuple = ()
    properties: tuple = ()
    excluded_commands: frozenset | None = None
    omitted_properties: tuple = ()
    substituted_properties: tuple = ()
    events: tuple = ()
    missing_commands: tuple = ()
    user_visibility: tuple | None = None


@dataclass(frozen=True)
class ExportCandidate:
    path: str
    before: bytes | None
    stream: bytes
    controls: tuple | None
    properties: tuple
    appearance: form_conditional_appearance.Projection | None = None
    tables: tuple = ()
    visual_settings: dict | None = None


class UnverifiedLegacyLayout(ValueError):
    """A recognized container includes an unverified native record."""


@lru_cache(maxsize=1)
def implicit_records():
    path = Path(__file__).with_name('managed_form_visual_profiles.json')
    return json.loads(path.read_text(encoding='utf-8'))


def layout_items(visual, end):
    """Find the counted sequence of measured controls before the trailer."""
    candidates = []
    for count in range(1,min(200,(end-1)//2)+1):
        begin = end-2*count-1
        atom = visual[begin]
        if not isinstance(atom,native.Atom) or atom.quoted or native.val(atom)!=str(count):
            continue
        pairs = visual[begin+1:end]
        if all(isinstance(cls,native.Atom) and not cls.quoted and GUID.fullmatch(native.val(cls))
               for cls in pairs[::2]):
            candidates.append(pairs)
    return candidates[0] if len(candidates)==1 else ()


def project_implicit_panel(panel, name, suffix, kind, template):
    if not isinstance(panel,list) or len(panel)!=29 or native.render(panel[5])!=str(kind):
        raise ValueError('Unverified action panel layout')
    if control_identity(panel,6)[1]!=name+suffix:
        raise ValueError('Unverified action panel name')
    implicit = list(panel)
    implicit[1] = [native.atom(0)]
    implicit[5] = native.atom(10)
    implicit[6] = native.atom('',True)
    if native.render(implicit)!=template['selection_bar']:
        raise ValueError('Unverified action panel content')
    panel[1] = implicit[1]
    panel[2] = native.atom(1)


def role_visibility(value):
    """Read the counted common and role flags from the typed visibility slot."""
    if not isinstance(value,list) or len(value)!=2 or native.render(value[0])!='0':
        return None
    body = value[1]
    if not isinstance(body,list) or len(body)<5 or len(body)%2!=1 or native.render(body[0])!='0':
        return None
    count = (len(body)-3)//2
    common = VISIBILITY_FLAGS.get(native.render(body[1]))
    if common is None or native.render(body[2])!=str(count):
        return None
    roles = {}
    for identity,flag in zip(body[3::2],body[4::2]):
        key = native.render(identity)
        flag = VISIBILITY_FLAGS.get(native.render(flag))
        if not GUID.fullmatch(key) or flag is None or key in roles:
            return None
        roles[key] = flag
    return common,tuple(roles.items())


def project_field(row, template):
    revision = native.render(row[0])
    size = {'47':72,'48':74}.get(revision)
    if size is None or len(row) not in (size,size+1):
        raise ValueError('Unverified legacy field layout')
    extra = len(row)-size
    visibility = None
    if extra and native.render(row[5]) not in VISIBLE_DEFAULTS:
        visibility = role_visibility(row[5])
        if visibility is None:
            raise ValueError('Unverified conditional field layout')
    if native.render(row[4])!=str(extra) or native.render(row[62+extra])!='1':
        raise ValueError('Unverified conditional field layout')
    identity = control_identity(row,6+extra)
    options = input_properties(row,extra)
    kind = 'InputField' if options else ''
    bag = row[39+extra]
    field_kind = native.render(row[5+extra])
    events = ()
    if (native.render(row[5+extra])=='9' and isinstance(bag,list)
            and len(bag)==16 and native.render(bag[0])=='4'):
        visible = native.render(row[43+extra])
        if visible not in ('0','1'):
            raise ValueError('Unverified legacy progress bar visibility')
        kind = 'ProgressBarField'
        options = (('Visible','false' if visible=='0' else None),)
    if (native.render(row[5+extra])=='4' and isinstance(bag,list)
            and len(bag)==26 and native.render(bag[0])=='12'):
        start_drag = native.render(bag[14])
        if start_drag not in ('0','1'):
            raise ValueError('Unverified legacy picture drag flag')
        kind = 'PictureField'
        options = (('EnableStartDrag','true' if start_drag=='1' else None),)
    if kind=='InputField':
        multiple = bag[62]
        if (isinstance(multiple,list) and len(multiple)==20 and native.render(multiple[0])=='1'
                and native.render(multiple[1])=='1'):
            multiple[1] = native.atom(2)
            options += (('MultipleValuesHyperlink','true'),)
    if (native.render(row[5+extra])=='11' and isinstance(bag,list)
            and len(bag)==11 and native.render(bag[0])=='1'):
        chart_events = event_handlers(bag[5])
        if chart_events is not None and chart_events.keys()=={CHART_VALUE_EDIT}:
            kind = 'ChartField'
            events = (('OnValueEdit',chart_events[CHART_VALUE_EDIT]),)
    if (field_kind=='8' and isinstance(bag,list) and len(bag)==24 and native.render(bag[0])=='6'
            and native.render(bag[11])=='{4,3,{-1},3}'):
        kind = 'CalendarField'
        options = (('BorderColor','style:FormBackColor'),)
    if field_kind=='19' and isinstance(bag,list) and len(bag)==11 and native.render(bag[0])=='1':
        title = native.render(row[7+extra])
        hyperlink = native.render(bag[9])
        planner_events = event_handlers(bag[7])
        if (title not in ('0','1') or hyperlink not in ('0','1')
                or planner_events is None and native.render(bag[7])!='{0,1,0}'
                or planner_events is not None and not planner_events.keys()<=PLANNER_EVENTS.keys()):
            raise ValueError('Unverified legacy planner properties or events')
        kind = 'PlannerField'
        options = (('TitleLocation','None' if title=='0' else None),
                   ('DimensionItemHyperlink','true' if hyperlink=='1' else None))
        events = tuple((PLANNER_EVENTS[key],handler) for key,handler in (planner_events or {}).items())
    project_implicit_panel(row[63+extra],identity[1],template['selection_bar_suffix'],10,template)
    if revision=='47':
        row[0] = native.atom(48)
        row.extend((native.atom(0),native.atom(0)))
    return Control(identity,kind=kind,properties=options,events=events,user_visibility=visibility)


def input_properties(row, extra):
    """Expected properties known to be omitted by some stock readers."""
    bag = row[39+extra]
    if (native.render(row[5+extra])!='2' or not isinstance(bag,list)
            or len(bag)!=71 or native.render(bag[0])!='38'):
        return ()
    expected = []
    for slot,(tag,values) in INPUT_OPTIONS.items():
        code = native.render(bag[slot])
        if code not in values:
            raise ValueError('Unverified legacy input property '+tag)
        expected.append((tag,values[code]))
    return tuple(expected)


def project_button(row, _template):
    """The measured button is already in the stock decoder's native revision."""
    extra = form_layout_properties.button_offset(row)
    if extra and native.render(row[4]) not in VISIBLE_DEFAULTS:
        raise ValueError('Unverified legacy button layout')
    properties = ()
    if native.render(row[52+extra])=='1':
        alignment = native.render(row[55+extra])
        if alignment not in ('0','3'):
            raise ValueError('Unverified legacy card button alignment')
        properties = (('ShowAsCard','true'),
                      ('CardPictureAndTitleAlign','CenterHorizontallyCenterVertically' if alignment=='3' else None))
    substitutions = ()
    if native.render(row[19+extra])=='{4,4,{9},5}':
        row[19+extra][2][0] = native.atom(7)
        properties += (('BackColor','pal:Purple'),)
        substitutions = (('BackColor','pal:Blue'),)
    return Control(control_identity(row,5+extra),kind='Button',properties=properties,substituted_properties=substitutions)


def project_decoration(row, _template):
    """Keep witnessed label and picture records in the stock decoder's layout."""
    extra = len(row)-36
    if (native.render(row[0])!='12' or extra not in (0,1) or native.render(row[4])!=str(extra)
            or extra and native.render(row[5]) not in VISIBLE_DEFAULTS):
        raise ValueError('Unverified legacy form decoration layout')
    kind = DECORATION_KINDS.get(native.render(row[5+extra]))
    if kind is None:
        raise ValueError('Unverified legacy form decoration kind')
    tag,version = kind
    properties = row[18+extra]
    if (not isinstance(properties,list) or not properties or native.render(properties[0])!=version
            or native.render(row[19+extra])!='1' or native.render(row[25+extra])!='1'):
        raise ValueError('Unverified legacy form decoration properties')
    menu,tooltip = row[20+extra],row[26+extra]
    if (native.render(menu[0])!='22' or native.render(menu[5])!='8'
            or native.render(tooltip[0])!='12' or native.render(tooltip[5])!='0'):
        raise ValueError('Unverified legacy form decoration companions')
    return Control(control_identity(row,6+extra),kind=tag,decorations=(
        ('ContextMenu',control_identity(menu,6)),('ExtendedTooltip',control_identity(tooltip,6))))


def project_group(row, template):
    """Read the counted group children and extend witnessed older property bags."""
    extra = int(native.render(row[4]))
    if (native.render(row[0])!='22' or extra not in (0,1)
            or extra and native.render(row[5]) not in VISIBLE_DEFAULTS):
        raise ValueError('Unverified legacy group layout')
    code = int(native.render(row[5+extra]))
    if not 0<=code<len(GROUP_KINDS):
        raise ValueError('Unverified legacy group kind')
    kind = GROUP_KINDS[code]
    identity = control_identity(row,6+extra)
    bag = row[20+extra]
    if not isinstance(bag,list) or not bag:
        raise ValueError('Unverified legacy group properties')
    upgrade = GROUP_BAG_DEFAULTS.get((kind,native.render(bag[0]),len(bag)))
    omit_title = (kind=='UsualGroup' and upgrade is not None
                  and native.render(bag[4])=='1' and native.render(bag[5])=='{0}')
    if upgrade is not None:
        revision,defaults = upgrade
        bag[0] = native.atom(revision)
        bag.extend(native.atom(value) for value in defaults)
    properties = ()
    if kind=='UsualGroup' and len(bag)==42 and native.render(bag[0])=='38':
        show_title = native.render(bag[4])
        if show_title not in ('0','1'):
            raise ValueError('Unverified legacy group title flag')
        properties = (('ShowTitle','false' if show_title=='0' else None),)
    start = 22+extra
    count = int(native.render(row[start-1]))
    end = start+2*count
    if not 0<=count<=200 or len(row)-end!=8:
        raise ValueError('Unverified legacy group child count or trailer')
    children = project_children(row[start:end],template)
    return Control(identity,kind=kind,children=children,properties=properties,
                   omitted_properties=(('ShowTitle','false'),) if omit_title else ())


def column_control(kind, row):
    revisions, flag_slot, name_slot = form_layout_properties.SUPPORTED_CONTROLS[kind]
    extra = int(native.render(row[flag_slot]))
    if extra not in (0,1) or native.render(row[0]) not in revisions:
        raise ValueError('Unverified native table column')
    return control_identity(row,name_slot+extra)


def project_column_group(row, identity):
    extra = int(native.render(row[4]))
    if native.render(row[5+extra])!='2':
        return None
    bag = row[20+extra]
    if not isinstance(bag,list) or len(bag)!=len(COLUMN_GROUP_V4):
        return None
    signature = tuple(native.render(item) for item in bag)
    if (signature[:11]+('0',)+signature[12:]!=COLUMN_GROUP_V4 or signature[11] not in ('0','1')
            or extra and native.render(row[5]) not in VISIBLE_DEFAULTS):
        return None
    start = 22+extra
    count = int(native.render(row[start-1]))
    end = start+2*count
    if not 0<count<=200 or len(row)-end!=8:
        raise ValueError('Unverified revision 4 column group children')
    children = []
    for kind,child in zip(row[start:end:2],row[start+1:end:2]):
        if native.render(kind)!=FIELD_CLASS:
            raise ValueError('Unverified revision 4 column group child class')
        children.append(Control(column_control(FIELD_CLASS,child)))
    if len({child.identity for child in children})!=count:
        raise ValueError('Ambiguous revision 4 column group children')
    return bag,Control(identity,kind='ColumnGroup',children=tuple(children))


def project_column_groups(raw):
    """Upgrade verified revision 4 group wrappers in a disposable form stream."""
    if ROOT.match(raw) is None:
        return raw,()
    try:
        visual = forms.bundle(raw)[1]
    except ValueError:
        return raw,()
    edits = []
    tables = []
    for kind,table in form_layout_properties.control_rows(visual):
        if kind!=TABLE_CLASS:
            continue
        columns = []
        changes = []
        try:
            _,identity,_,end,tail = form_layout_properties.table_bounds(table)
            for kind_node,row in zip(table[end+7:tail:2],table[end+8:tail:2]):
                cls = native.render(kind_node)
                if cls not in (FIELD_CLASS,GROUP_CLASS):
                    raise ValueError('Unverified table column class')
                column = column_control(cls,row)
                older = project_column_group(row,column) if cls==GROUP_CLASS else None
                if older is None:
                    columns.append(Control(column))
                    continue
                bag,proof = older
                normalized = [native.atom(5),*bag[1:],native.atom(2)]
                changes.append((bag.start,bag.end,native.render_native_text(normalized)))
                columns.append(proof)
        except (IndexError,KeyError,ValueError):
            continue
        if changes and len({item.identity for item in columns})==len(columns):
            tables.append(Control(identity,kind='Table',children=tuple(columns)))
            edits.extend(changes)
    return (native_collections.splice(raw,raw.decode('utf-8-sig'),edits),tuple(tables)) if edits else (raw,())


def matches_column_tables(root, tables):
    for expected in tables:
        matched = [node for node in root.iter(forms.Q+'Table')
                   if (node.get('id'),node.get('name'))==expected.identity]
        if len(matched)!=1 or not matches_controls(matched[0],expected.children):
            return False
    return True


def detached_column_titles(raw, groups):
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    if root.tag!=forms.Q+'Form':
        return None,None
    titles = {}
    for table in root.iter(forms.Q+'Table'):
        table_id = table.get('id'),table.get('name')
        for group in table.findall(CHILDREN+'/'+forms.Q+'ColumnGroup'):
            key = table_id,(group.get('id'),group.get('name'))
            if key not in groups:
                continue
            nodes = group.findall(forms.Q+'Title')
            if key in titles or len(nodes)>1:
                return None,None
            if not nodes:
                titles[key] = None
                continue
            title, = nodes
            titles[key] = xml_compare.canonical(title,scopes)
            group.remove(title)
    if titles.keys()!=groups:
        return None,None
    return xml_compare.canonical(root,scopes),titles


def native_column_titles(visual, groups):
    result = {}
    for kind,row in form_layout_properties.control_rows(visual):
        if kind!=TABLE_CLASS:
            continue
        try:
            _,table,_,end,tail = form_layout_properties.table_bounds(row)
        except (ValueError,IndexError):
            continue
        if not any(table==key[0] for key in groups):
            continue
        for kind_node,group in zip(row[end+7:tail:2],row[end+8:tail:2]):
            if native.render(kind_node)!=GROUP_CLASS:
                continue
            identity = table,column_control(GROUP_CLASS,group)
            if identity not in groups:
                continue
            extra = int(native.render(group[4]))
            title = group[7+extra]
            if identity in result or native.render(group[5+extra])!='2' or not isinstance(title,list):
                raise ValueError('Unverified native column group title')
            result[identity] = title
    if result.keys()!=groups:
        raise ValueError('Native column group title is missing from the form')
    return result


def retain_column_group_titles(source, donor, original, target):
    """Keep the original bindings for a verified column-group title-only edit."""
    if b'ColumnGroup' not in original or b'ColumnGroup' not in target:
        return donor
    before,after = forms.bundle(source),forms.bundle(donor)
    if native.render(before[3])==native.render(after[3]):
        return donor
    groups = {(table.identity,group.identity) for table in project_column_groups(source)[1]
              for group in table.children if group.kind=='ColumnGroup'}
    if not groups:
        return donor
    old_layout,old_titles = detached_column_titles(original,groups)
    new_layout,new_titles = detached_column_titles(target,groups)
    if old_layout is None or old_layout!=new_layout:
        return donor
    changed = {key for key,old in old_titles.items() if old!=new_titles[key]}
    if not changed:
        return donor
    old_slots = native_column_titles(before[1],changed)
    new_slots = native_column_titles(after[1],changed)
    donor_text = donor.decode('utf-8-sig')
    edits = [(old_slots[key].start,old_slots[key].end,donor_text[new_slots[key].start:new_slots[key].end])
             for key in changed]
    return native_collections.splice(source,source.decode('utf-8-sig'),edits)


def detached_label_titles(raw):
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    titles = {}
    for label in root.iter(forms.Q+'LabelDecoration'):
        identity = label.get('id'),label.get('name')
        nodes = label.findall(forms.Q+'Title')
        if None in identity or identity in titles or len(nodes)>1:
            return None,{}
        titles[identity] = xml_compare.canonical(nodes[0],scopes) if nodes else None
        if nodes:
            label.remove(nodes[0])
    return xml_compare.canonical(root,scopes),titles


def native_plain_label_titles(visual, identities):
    result = {}
    for _,row in form_layout_properties.control_rows(visual,classes=(DECORATION_CLASS,)):
        try:
            proof = project_decoration(row,None)
        except (IndexError,TypeError,ValueError):
            continue
        identity = proof.identity
        if proof.kind!='LabelDecoration' or identity not in identities:
            continue
        extra = int(native.render(row[4]))
        title,mirror = row[7+extra],row[23+extra]
        if (identity in result or not isinstance(title,list) or not isinstance(mirror,list)
                or len(mirror)!=3 or native.render(mirror)!=native.render([native.atom(1),title,native.atom(0)])):
            return {}
        result[identity] = title,mirror
    return result


def retain_label_titles(source, donor, original, target):
    """Keep the original layout when the whole XML changes only plain label titles."""
    if b'LabelDecoration' not in original or b'LabelDecoration' not in target:
        return donor
    old_layout,old_titles = detached_label_titles(original)
    new_layout,new_titles = detached_label_titles(target)
    if old_layout is None or old_layout!=new_layout or old_titles.keys()!=new_titles.keys():
        return donor
    changed = {key for key,old in old_titles.items() if old!=new_titles[key]}
    if not changed:
        return donor
    old_slots = native_plain_label_titles(forms.bundle(source)[1],changed)
    new_slots = native_plain_label_titles(forms.bundle(donor)[1],changed)
    if old_slots.keys()!=changed or new_slots.keys()!=changed:
        return donor
    donor_text = donor.decode('utf-8-sig')
    edits = [(old.start,old.end,donor_text[new.start:new.end])
             for key in changed for old,new in zip(old_slots[key],new_slots[key])]
    return native_collections.splice(source,source.decode('utf-8-sig'),edits)


def project_table_search(row, kind, *, link=''):
    if (not isinstance(row,list) or not row
            or (native.render(row[0]),len(row)) not in (('5',24),('6',25))
            or native.render(row[5])!=str(kind) or native.render(row[14])!='1'
            or native.render(row[16])!='1'):
        raise ValueError('Unverified legacy table search decoration')
    identity = control_identity(row,6)
    reference = native.atom(link,True)
    if len(row)==24:
        row[0] = native.atom(6)
        row.append(reference)
    elif native.render(row[-1])!=native.render(reference):
        raise ValueError('Unverified legacy table search link')
    return identity


def project_standalone_search(row, _template):
    if (len(row)!=26 or native.render(row[0])!='6' or native.render(row[4])!='1'
            or native.render(row[5]) not in VISIBLE_DEFAULTS or native.render(row[6])!='0'
            or native.render(row[15])!='1' or native.render(row[17])!='1' or native.render(row[25])!='""'):
        raise ValueError('Unverified standalone search decoration')
    return Control(control_identity(row,7),kind='SearchStringAddition',decorations=(
        ('ContextMenu',control_identity(row[16],6)),('ExtendedTooltip',control_identity(row[18],6))))


def linked_table_search(search, action_name):
    linked = deepcopy(search)
    original = native.val(search[6])
    linked[1] = [native.atom(0)]
    linked[6] = native.atom(action_name,True)
    linked[-1] = search[6]
    for slot in (15,17):
        row = linked[slot]
        _, name = control_identity(row,6)
        if not name.startswith(original):
            raise ValueError('Unverified linked table search decoration')
        row[1] = [native.atom(0)]
        row[6] = native.atom(action_name+name.removeprefix(original),True)
    return linked


def project_linked_search(row, visible, action_name, kind):
    if project_table_search(row,kind,link=native.val(visible[6]))[1]!=action_name:
        raise ValueError('Unverified linked table search name')
    projected = linked_table_search(row,action_name)
    projected[-1] = visible[6]
    expected = linked_table_search(visible,action_name)
    for slot,suffix in ((15,'КонтекстноеМеню'),(17,'РасширеннаяПодсказка')):
        if native.render(projected[slot][6])!=native.render(native.atom(action_name+suffix,True)):
            raise ValueError('Unverified linked table search child name')
        expected[slot][6] = projected[slot][6]
    if native.render(projected)!=native.render(expected):
        raise ValueError('Unverified linked table search content')
    return projected


def project_table(row, template):
    """Project a measured revision 70 or 73 table, preserving explicit values."""
    revision,identity,properties_slot,end,tail = form_layout_properties.table_bounds(row)
    name = identity[1]
    keys = [int(native.render(item)) for item in row[properties_slot+1:end:2]]
    properties = dict(zip(keys,row[properties_slot+2:end:2]))
    references = row[end+1]
    if (not isinstance(references,list) or native.render(references[0])!=str(len(references)-1)
            or any(not GUID.fullmatch(native.render(item)) for item in references[1:])):
        raise ValueError('Unverified legacy table header controls')
    excluded = None
    missing_commands = ()
    if revision=='70' and len(references)>1:
        identifiers = {native.render(item) for item in references[1:]}
        if len(identifiers)!=len(references)-1 or not identifiers<=TABLE70_EXCLUDED_COMMANDS.keys():
            raise ValueError('Unverified legacy table excluded commands')
        excluded = frozenset(TABLE70_EXCLUDED_COMMANDS[key] for key in identifiers)
    elif any(native.val(item)==EDIT_LIST_COMMAND for item in references[1:]):
        if sum(native.val(item)==EDIT_LIST_COMMAND for item in references[1:])!=1:
            raise ValueError('Duplicate native EditList exclusion')
        missing_commands = ('EditList',)
    decorations = [('ContextMenu',control_identity(row[end+3],6)),('AutoCommandBar',control_identity(row[end+5],6))]
    start = end+7
    if start==tail:
        raise ValueError('Unverified legacy table column count or trailer')
    columns = row[start:tail]
    if any(native.render(item) not in (FIELD_CLASS,GROUP_CLASS) for item in columns[::2]):
        raise ValueError('Unverified legacy table column classes')
    children = project_children(columns,template)
    if any(child.kind!='ColumnGroup' for cls,child in zip(columns[::2],children) if native.render(cls)==GROUP_CLASS):
        raise ValueError('Unverified legacy table column group kind')
    if native.render(row[tail+10])!='1':
        raise ValueError('Unverified legacy table tooltip')
    decorations.append(('ExtendedTooltip',control_identity(row[tail+11],6)))
    searches = []
    for kind,(tag,_) in enumerate(TABLE_SEARCH):
        slot = tail+16+2*kind
        if native.render(row[slot-1])!='1':
            raise ValueError('Unverified legacy table search marker')
        search = row[slot]
        decorations.append((tag,project_table_search(search,kind)))
        for nested,child_slot in (('ContextMenu',15),('ExtendedTooltip',17)):
            decorations.append((tag+'/'+nested,control_identity(search[child_slot],6)))
        searches.append(search)
    required = native.render(form_layout_properties.table_slot(row,tail))
    verified_properties = [('MarkRequiredComplete',TABLE_REQUIRED_MARKS[required])]
    suffix = template['selection_bar_suffix']
    project_implicit_panel(row[tail+45],name,suffix,10,template)
    project_implicit_panel(row[tail+51],name,'ДействияСтроки',11,template)
    if revision=='70':
        row.extend(native.atom(value) for value in (0,0,0))
        for kind in (0,2):
            row.extend((native.atom(1),linked_table_search(searches[kind],name+suffix+TABLE_SEARCH[kind][1])))
        for key,default in TABLE_DEFAULTS.items():
            if key not in properties:
                properties[key] = native.Parser(default).documents()[0]
        row[properties_slot:end] = [native.atom(len(properties))]+[item for key,value in sorted(properties.items())
                                                                   for item in (native.atom(key),value)]
        row[0] = native.atom(73)
    else:
        cell_links = native.render(row[tail+60])
        if (tuple(native.render(item) for item in row[tail+58:tail+60])!=('0','0')
                or cell_links not in ('0','1','3') or native.render(row[tail+61])!='1'
                or native.render(row[tail+63])!='1'):
            raise ValueError('Unverified linked table search markers')
        if cell_links=='1':
            row[tail+60] = native.atom(0)
            verified_properties.append(('CellHyperlinksRepresentation','AutoForSingle'))
        elif cell_links=='3':
            verified_properties.append(('CellHyperlinksRepresentation','DontShow'))
        if native.render(row[tail+53])=='1':
            verified_properties.append(('MobileDeviceTableType','List'))
        for kind,offset in ((0,62),(2,64)):
            action_name = name+suffix+TABLE_SEARCH[kind][1]
            row[tail+offset] = project_linked_search(row[tail+offset],searches[kind],action_name,kind)
    return Control(identity,kind='Table',children=children,decorations=tuple(decorations),
                   properties=tuple(verified_properties),excluded_commands=excluded,missing_commands=missing_commands)


def project_children(pairs, template):
    handlers = {FIELD_CLASS:project_field,TABLE_CLASS:project_table,GROUP_CLASS:project_group,
                BUTTON_CLASS:project_button,DECORATION_CLASS:project_decoration,
                STANDALONE_SEARCH_CLASS:project_standalone_search}
    result = []
    for marker,row in zip(pairs[::2],pairs[1::2]):
        kind = native.render(marker)
        if kind not in handlers:
            raise ValueError('Unverified legacy form element class: '+kind)
        result.append(handlers[kind](row,template))
    if (len({item.identity[0] for item in result})!=len(result)
            or len({item.identity[1].casefold() for item in result})!=len(result)):
        raise ValueError('Duplicate legacy form control identities')
    return tuple(result)


@dataclass(frozen=True)
class ImplicitPanels:
    stream: bytes
    panels: tuple

    def restore(self, raw):
        match = ROOT.match(raw)
        if match is None or match[1]!=b'59':
            raise ValueError('Implicit command panels require a revision 59 form')
        visual = forms.bundle(raw)[1]
        _,slots = form_layout_properties.root_trailer_slots(visual)
        if any(native.render(visual[slot])!='0' for slot in slots):
            raise ValueError('Compiled form unexpectedly contains an implicit command panel')
        updates = []
        for index,text in self.panels:
            flag = visual[slots[index]]
            updates.append((flag.start,flag.end,text))
        return native_collections.splice(raw,raw.decode('utf-8-sig'),updates)


def project_implicit_panels(raw):
    """Hide exact empty standard panel tuples from the compiler."""
    match = ROOT.match(raw)
    if match is None or match[1]!=b'59':
        return None
    try:
        visual = forms.bundle(raw)[1]
        _,slots = form_layout_properties.root_trailer_slots(visual)
    except (ValueError,IndexError):
        return None
    template = implicit_records()
    text = raw.decode('utf-8-sig')
    updates = []
    panels = []
    for index,(slot,expected) in enumerate(zip(slots,(*template['root_bars'],template['fab_bar']))):
        flag = visual[slot]
        if native.render(flag)=='0':
            continue
        panel = visual[slot+1]
        if native.render(panel)!=expected:
            return None
        updates.append((flag.start,panel.end,'0'))
        panels.append((index,text[flag.start:panel.end]))
    if not panels:
        return None
    stream = native_collections.splice(raw,text,updates)
    return ImplicitPanels(stream,tuple(panels))


def project(raw, *, strict=False):
    """Convert only witnessed, implicit UI records in the disposable visual slot."""
    match = ROOT.match(raw)
    if match is None:
        return None
    version = match[1].decode('ascii')
    has_container = False
    try:
        body = forms.interface(raw)
        visual = body[1]
        if not isinstance(visual,list):
            return None
        start = max(0,len(visual)-(16 if version=='55' else 20))
        marker = '{'+version+',0}'
        revisions = [index for index in range(start,len(visual)) if native.render(visual[index])==marker]
        if len(revisions)!=1:
            return None
        revision = revisions[0]
        end = revision-23
        pairs = layout_items(visual,end)
        has_container = any(native.val(kind) in (TABLE_CLASS,GROUP_CLASS) for kind in pairs[::2])
        trailer = visual[end:]
        if version=='59' and native.render(trailer[2])=='0':
            return None
        template = implicit_records()
        if end<21 or native.render(trailer[2])!='1' or native.render(trailer[3])!=template['navigator']:
            raise ValueError('Unverified legacy form navigator')
        cursor = 27
        panels = []
        for panel in template['root_bars']:
            flag = native.val(trailer[cursor])
            if flag=='1':
                bar = trailer[cursor+1]
                if native.render(bar)==panel:
                    panels.append(cursor)
                elif not (isinstance(bar,list) and len(bar)>=3 and native.render(bar[2])=='1'
                          and native.render([*bar[:2],native.atom(0),*bar[3:]])==panel):
                    raise ValueError('Unverified legacy form command panel')
                cursor+=2
            elif flag=='0':
                cursor+=1
            else:
                raise ValueError('Unverified legacy form command panel')
        properties = ()
        if version=='55':
            tail = trailer[cursor:]
            expected_tail = 4
        else:
            fab = cursor+5
            title_location = native.render(form_layout_properties.title_slot(visual))
            properties = (('ChildItemsTitleLocation',TITLE_LOCATIONS[title_location]),)
            flag = native.render(trailer[fab])
            if flag=='1' and native.render(trailer[fab+1])==template['fab_bar']:
                panels.append(fab)
                tail = trailer[cursor:fab]+trailer[fab+2:]
            elif flag=='1' and native.render(trailer[fab+1])==template['implicit_fab_bar']:
                tail = trailer[cursor:fab]+trailer[fab+2:]
            elif flag=='0':
                tail = trailer[cursor:fab]+trailer[fab+1:]
            else:
                raise ValueError('Unverified legacy form FAB command panel')
            expected_tail = 7
        if len(tail)!=expected_tail or any(not isinstance(node,native.Atom) or node.quoted for node in tail):
            raise ValueError('Unverified legacy form trailer')
        if version=='59':
            scale = native.render(tail[-1])
            if scale not in SCALE_VARIANTS:
                raise ValueError('Unverified legacy form scale variant')
            properties += (('ScaleVariant',SCALE_VARIANTS[scale]),)
        controls = project_children(pairs,template)
        if not controls:
            raise ValueError('Missing legacy form control identities')
        visual[0] = native.atom(59)
        visual[revision][0] = native.atom(59)
        for slot in (*reversed(panels),2):
            visual[end+slot:end+slot+2] = [native.atom(0)]
        if version=='55':
            visual.extend(native.atom(value) for value in (0,0,2,0))
        converted = native_collections.splice(raw,raw.decode('utf-8-sig'),
            [(visual.start,visual.end,native.render_native_text(visual))])
        return converted,controls,properties
    except (AttributeError,IndexError,TypeError,ValueError) as error:
        if has_container and strict:
            raise UnverifiedLegacyLayout(str(error)) from error
        return None


def controls(root):
    items = root.find(CHILDREN)
    return [(node.get('id'),node.get('name')) for node in items] if items is not None else []


def read_form(file):
    if file.stat().st_size>limits.get('export_file_bytes'):
        raise ValueError('Oversized legacy managed form export')
    raw = file.read_bytes()
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root = ET.fromstring(raw)
    if root.tag!=forms.Q+'Form':
        raise ValueError('Expected managed form during legacy layout export')
    return raw,root


def matches_visibility(node, visibility, role_names):
    common,roles = visibility
    expected = {role_names[key]:flag for key,flag in roles if key in role_names}
    if len(expected)!=len(roles):
        return False
    sections = node.findall(forms.Q+'UserVisible')
    if len(sections)!=1 or sections[0].attrib or not len(sections[0]):
        return False
    common_flag,*flags = sections[0]
    if common_flag.tag!=READABLE+'Common' or common_flag.attrib or len(common_flag) or common_flag.text!=common:
        return False
    if len(flags)!=len(roles) or any(flag.tag!=READABLE+'Value' or set(flag.attrib)!={'name'} or len(flag) for flag in flags):
        return False
    return {flag.get('name'):flag.text for flag in flags}==expected


def matches_controls(root, expected, role_names=None):
    if controls(root)!=[item.identity for item in expected]:
        return False
    items = root.find(CHILDREN)
    if items is None:
        return not expected
    for node,item in zip(items,expected):
        if item.kind and node.tag!=forms.Q+item.kind:
            return False
        if item.children is not None and not matches_controls(node,item.children,role_names):
            return False
        for path,identity in item.decorations:
            child = node.find('/'.join(forms.Q+part for part in path.split('/')))
            if child is None or (child.get('id'),child.get('name'))!=identity:
                return False
        if any(node.findtext(forms.Q+tag)!=value for tag,value in item.properties):
            return False
        if item.user_visibility is not None and not matches_visibility(node,item.user_visibility,role_names or {}):
            return False
        if item.excluded_commands is not None:
            commands = node.findall(forms.Q+'CommandSet/'+forms.Q+'ExcludedCommand')
            if len(commands)!=len(item.excluded_commands) or {value.text for value in commands}!=item.excluded_commands:
                return False
        if item.events and tuple((event.get('name'),event.text)
                                 for event in node.findall(forms.Q+'Events/'+forms.Q+'Event'))!=item.events:
            return False
        if item.missing_commands:
            names = [entry.text for entry in node.findall(forms.Q+'CommandSet/'+forms.Q+'ExcludedCommand')]
            if any(names.count(name)!=1 for name in item.missing_commands):
                return False
    return True


def walk_controls(controls):
    pending = list(controls or ())
    while pending:
        item = pending.pop()
        yield item
        if item.children:
            pending.extend(item.children)


def visible_role_names(controls, rows, directory, known):
    """Bind requested visibility roles to their exported original declarations."""
    for item in walk_controls(controls):
        if item.user_visibility is None:
            continue
        for key,_ in item.user_visibility[1]:
            if key in known:
                continue
            paths = [name for name in rows.get(key,{}).get('outputs',())
                     if name.startswith('Roles/') and name.endswith('.xml') and name.count('/')==1]
            if len(paths)!=1:
                continue
            try:
                definition = module_asset_export.owner_declaration(directory,paths[0],key)
            except ValueError:
                continue
            if definition is not None and definition[0]=='Role':
                known[key] = 'Role.'+definition[1]


def restore_control_properties(raw, root, controls, root_properties=()):
    """Correct properties at the root and control identities verified by the layout."""
    expected = {}
    root_values = {name:value for name,value in root_properties if name=='ScaleVariant' and value is not None}
    if root_values:
        expected[forms.Q+'Form',None] = root_values,(),{}
    for item in walk_controls(controls):
        additions = {name:value for name,value in item.properties if value is not None
                     and (item.kind in ('InputField','ProgressBarField','PictureField','Button','CalendarField','PlannerField')
                          or item.kind=='Table' and name in ('MobileDeviceTableType','CellHyperlinksRepresentation'))}
        if additions or item.omitted_properties:
            identity = forms.Q+item.kind,item.identity
            if identity in expected:
                raise ValueError('Duplicate native form property owner')
            expected[identity] = additions,item.omitted_properties,dict(item.substituted_properties)
    if not expected:
        return raw
    scopes = {}
    if any(substitutions or 'BorderColor' in additions for additions,_,substitutions in expected.values()):
        root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    changes = {}
    for node in root.iter():
        identity = None if node is root else (node.get('id'),node.get('name'))
        key = node.tag,identity
        if key not in expected:
            continue
        additions,omissions,substitutions = expected.pop(key)
        for name,value in additions.items():
            actual = form_layout_properties.explicit(node,name,None)
            if name=='BorderColor':
                context = node.find(forms.Q+name) if actual is not None else node
                if scopes[context].get('style')!=STYLE:
                    raise ValueError('Exported calendar border lacks the verified style namespace')
            if name in substitutions:
                scope = scopes[node.find(forms.Q+name)] if actual is not None else {}
                if scope.get('pal')!=PALETTE or actual not in (value,substitutions[name]):
                    raise ValueError('Exported value differs from the native button palette property')
                if actual!=value:
                    changes[identity,name] = value
            elif actual is None:
                changes[identity,name] = value
            elif actual!=value:
                raise ValueError('Exported value differs from the native form property: '+name)
        for name,surplus in omissions:
            if form_layout_properties.explicit(node,name,None)==surplus:
                changes[identity,name] = None
    if expected:
        raise ValueError('The exporter omitted an owner of a native form property')
    return form_layout_properties.edit_properties(raw,changes) if changes else raw


def restore_nested_controls(raw, controls):
    """Restore named chart callbacks and a witnessed standard command."""
    expected = {(forms.Q+item.kind,item.identity):item for item in walk_controls(controls)
                if item.events or item.missing_commands}
    if not expected:
        return raw
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    changed = False
    for node in root.iter():
        item = expected.pop((node.tag,(node.get('id'),node.get('name'))),None)
        if item is None:
            continue
        if item.events:
            sections = node.findall(forms.Q+'Events')
            if sections:
                if len(sections)!=1 or tuple((event.get('name'),event.text) for event in sections[0])!=item.events:
                    raise ValueError('Exported events differ from the native handlers')
            else:
                section = ET.SubElement(node,forms.Q+'Events')
                for event,handler in item.events:
                    ET.SubElement(section,forms.Q+'Event',name=event).text = handler
                changed = True
        if item.missing_commands:
            sections = node.findall(forms.Q+'CommandSet')
            if len(sections)>1:
                raise ValueError('Ambiguous exported table command set')
            if sections:
                commands, = sections
            else:
                commands = ET.Element(forms.Q+'CommandSet')
                index = next((index for index,child in enumerate(node) if child.tag in AFTER_COMMAND_SET),len(node))
                node.insert(index,commands)
            names = [entry.text for entry in commands.findall(forms.Q+'ExcludedCommand')]
            if None in names or len(names)!=len(set(names)):
                raise ValueError('Ambiguous exported table command set')
            for name in item.missing_commands:
                if name not in names:
                    entry = ET.Element(forms.Q+'ExcludedCommand')
                    entry.text = name
                    index = next((index for index,child in enumerate(commands)
                                  if child.tag==forms.Q+'ExcludedCommand' and child.text>name),len(commands))
                    commands.insert(index,entry)
                    changed = True
    if expected:
        raise ValueError('The exporter omitted an owner of a native event or command')
    return xml_namespaces.render(root,'',scopes).encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8') if changed else raw


def event_handlers(row):
    """Read the exact counted native event envelope."""
    if not isinstance(row,list) or not row or not isinstance(row[0],native.Atom):
        return None
    count = native.render(row[0])
    if not count.isascii() or not count.isdecimal() or len(row)!=5*int(count)+3:
        return None
    end = 1+2*int(count)
    names = row[1:end:2]
    handlers = row[2:end:2]
    if (not all(isinstance(item,native.Atom) and not item.quoted and GUID.fullmatch(native.val(item)) for item in names)
            or not all(isinstance(item,native.Atom) and item.quoted and native.val(item) for item in handlers)
            or tuple(native.render(item) for item in row[end:end+2])!=('1','0')):
        return None
    identifiers = [native.val(item) for item in names]
    repeated = [part for key in identifiers for part in (key,'0','1')]
    if len(set(identifiers))!=len(identifiers) or list(map(native.render,row[end+2:]))!=repeated:
        return None
    return {key:native.val(handler) for key,handler in zip(identifiers,handlers)}


def native_root_event_handlers(visual):
    """Read aliases backed by their entries in the root event table."""
    witnessed = {}
    for row in visual:
        known = {key:value for key,value in (event_handlers(row) or {}).items() if key in ROOT_EVENT_ALIASES}
        if known.keys() & witnessed.keys():
            raise ValueError('Ambiguous native root event alias')
        witnessed.update(known)
    return witnessed


def restore_root_events(raw, root, source):
    events = forms.Q+'Events/'+forms.Q+'Event'
    aliases = set(ROOT_EVENT_ALIASES)|set(ROOT_EVENT_ALIASES.values())
    if (not any(node.get('name') in aliases for node in root.findall(events))
            and not any(identifier.encode('ascii') in source for identifier in ROOT_EVENT_ALIASES)):
        return raw
    native_handlers = native_root_event_handlers(forms.bundle(source)[1])
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    rows = root.findall(events)
    allowed = set(native_handlers)|{ROOT_EVENT_ALIASES[identifier] for identifier in native_handlers}
    if any(node.get('name') in aliases-allowed for node in rows):
        raise ValueError('Exported root event differs from the native handler')
    renamed = False
    for key,handler in native_handlers.items():
        name = ROOT_EVENT_ALIASES[key]
        matched = [node for node in rows if node.get('name') in (key,name)]
        if len(matched)!=1:
            raise ValueError('Exported root event differs from the native handler')
        node, = matched
        if set(node.attrib)!={'name'} or len(node) or node.text!=handler:
            raise ValueError('Exported root event differs from the native handler')
        if node.get('name')==key:
            node.set('name',name)
            renamed = True
    if renamed:
        return xml_namespaces.render(root,'',scopes).encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')
    return raw


def verified_picture_references(root, source):
    ref = '{'+xml_namespaces.READABLE+'}Ref'
    literals = Counter()
    for picture in root.iter(forms.Q+'Picture'):
        nodes = picture.findall(ref)
        for node in nodes:
            value = (node.text or '').strip()
            if not UNRESOLVED_REFERENCE.search(value):
                continue
            reference = value.encode('utf-8')
            if len(nodes)!=1 or node.attrib or len(node) or reference not in form_standard_pictures.NATIVE_LITERAL_REFERENCES:
                return False
            literals[reference] += 1
    if source is None or not any(reference[2:] in source for reference in form_standard_pictures.NATIVE_LITERAL_REFERENCES):
        return not literals
    try:
        witnesses = Counter(reference for reference in form_standard_pictures.native_references(source)
                            if reference in form_standard_pictures.NATIVE_LITERAL_REFERENCES)
    except ValueError:
        return False
    return witnesses==literals


def valid_output(root, expected, properties=(), *, source=None, role_names=None):
    if (expected is not None and not matches_controls(root,expected,role_names)
            or any(root.findtext(forms.Q+tag)!=value for tag,value in properties)):
        return False
    if not verified_picture_references(root,source):
        return False
    if any(GUID.fullmatch(event.get('name','')) for event in root.iter(forms.Q+'Event')):
        return False
    return not any(UNRESOLVED_REFERENCE.search(node.text or '') for node in root.iter(forms.Q+'DataPath'))


def attributes(path, raw, projected_settings=()):
    document = xml_compare.file_document(path,raw)
    sections = [node for node,_ in document[3] if node[0]==forms.Q+'Attributes']
    for section in sections:
        for node,_ in section[3]:
            identity = node[1].get('id'),node[1].get('name')
            if node[0]==forms.Q+'Attribute' and identity in projected_settings:
                node[3] = [(child,tail) for child,tail in node[3] if child[0]!=forms.Q+'Settings']
    return sections


def conditional_rule_count(table, count):
    decoded = form_conditional_appearance.storage(table,count)
    return len(decoded[3]) if decoded is not None and decoded[3] is not None else 0


def verified_attributes(root, raw):
    body = forms.bundle(raw)
    entries = forms.attribute_entries(body)
    sections = root.findall(forms.Q+'Attributes')
    if len(sections)>1:
        return False
    section = list(sections[0]) if sections else ()
    actual = []
    appearance = []
    for node in section:
        if node.tag==forms.Q+'Attribute':
            actual.append((node.get('id'),node.get('name')))
        elif node.tag==forms.Q+'ConditionalAppearance':
            appearance.append(node)
        else:
            return False
    if len(appearance)>1 or appearance and (appearance[0].attrib
            or any(node.tag!=DCS_SETTINGS+'item' for node in appearance[0])):
        return False
    rules = conditional_rule_count(body[3],len(entries))
    return actual==forms.attribute_identities(entries) and (len(appearance[0]) if appearance else 0)==rules


def managed_layout_paths(rows, directory):
    layouts = {}
    for key,row in rows.items():
        if not key.endswith('.0') or row.get('part_count')!=1:
            continue
        if row.get('disposition')=='supported':
            paths = [path for path in row.get('outputs',()) if path.endswith(LAYOUT_PATH)]
            if len(paths)>1:
                raise ValueError('Multiple managed form layouts belong to one native record: '+key)
            if paths:
                layouts[key], = paths
        elif (row.get('disposition')=='failed' and not row.get('outputs')
              and any(marker in row.get('message','') for marker in (FAILED_LAYOUT,form_conditional_appearance.REJECTION))):
            oid = key.removesuffix('.0')
            declaration = rows.get(oid,{})
            outputs = declaration.get('outputs',())
            if declaration.get('disposition')!='supported' or len(outputs)!=1:
                continue
            name, = outputs
            if not name.endswith('.xml'):
                continue
            owner = module_asset_export.owner_declaration(directory,name,oid)
            if owner is not None and owner[0] in ('Form','CommonForm'):
                layouts[key] = name.removesuffix('.xml')+LAYOUT_PATH
    return layouts


def supplement(compiler, source, directory, platform, report, *, indexed, allow_partial):
    from calculation_form_export import replace_index
    from export_snapshot import write_files
    from ibcmd_backend import ExportMismatch, open_cf_records, replace_records
    from root_prefix_projection import source_stamp

    if not platform_profiles.legacy(platform):
        return
    storage = report.get('export',{}).get('storage',{})
    rows = {row['logical_key']:row for row in storage.get('entries',())}
    directory = Path(directory).resolve()
    layouts = managed_layout_paths(rows,directory)
    if not layouts:
        return
    stamp = source_stamp(source)
    candidates = {}
    edits = {}
    role_names = {}
    style_colors = None
    with open_cf_records(source,file_backed=True) as read:
        for key,path in layouts.items():
            raw = read(key)[1]
            failed = rows[key]['disposition']=='failed'
            verified_visual = True
            try:
                projected = project(raw,strict=True)
            except UnverifiedLegacyLayout:
                if not failed:
                    before,_ = read_form(module_asset_export.export_path(directory,path))
                    edits[path] = key,before,None
                    continue
                projected = None
                verified_visual = False
            else:
                if projected is None and not failed:
                    if form_layout_properties.ROOT.match(raw):
                        before,root = read_form(module_asset_export.export_path(directory,path))
                        try:
                            after = form_layout_properties.restore_xml(before,root,raw)
                        except ValueError:
                            after = None
                        if after!=before:
                            edits[path] = key,before,after
                    continue
            if projected is not None:
                visible_role_names(projected[1],rows,directory,role_names)
            if failed:
                owner,module = path.removesuffix(LAYOUT_PATH),export_coverage._form_module(raw)
                if module:
                    encoded = module.encode('utf-8-sig')
                    if len(encoded)>limits.get('export_file_bytes'):
                        raise ValueError('Oversized recovered form module: '+path)
                    edits[owner+MODULE_PATH] = key,None,encoded
                render_source,expected,properties = projected or (raw,None,())
                panels = project_implicit_panels(render_source) if projected is None and verified_visual else None
                if panels is not None:
                    render_source = panels.stream
                appearance = None
                tables = ()
                if verified_visual:
                    render_source,tables = project_column_groups(render_source)
                    try:
                        appearance = form_conditional_appearance.project(render_source)
                    except (ValueError,ET.ParseError):
                        pass
                stream = appearance.stream if appearance is not None else render_source
                if verified_visual:
                    stream,settings = form_visual_settings.project(stream)
                else:
                    settings = {}
                if appearance is not None or projected is not None or panels is not None or tables or settings:
                    candidates[key] = ExportCandidate(path,None,stream,expected,properties,appearance,tables,settings)
            else:
                before,root = read_form(module_asset_export.export_path(directory,path))
                stream,expected,properties = projected
                stream,settings = form_visual_settings.project(stream)
                if not settings and valid_output(root,expected,properties,source=raw,role_names=role_names):
                    try:
                        restore_root_events(before,root,raw)
                        after = form_layout_properties.restore_xml(before,root,raw)
                    except ValueError:
                        pass
                    else:
                        if after!=before:
                            edits[path] = key,before,after
                        continue
                candidates[key] = ExportCandidate(path,before,stream,expected,properties,visual_settings=settings)
        if not candidates and not edits:
            return
        versions = repository_cache.versions(read('versions')[1])
    if (report.get('command')!='export' or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=directory):
        raise ValueError('Legacy managed forms were exported from another CF or directory')

    if candidates:
        dropped = {name for name in rows if '.' in name and name not in candidates}
        updates = {key:row.stream for key,row in candidates.items()}
        updates['versions'] = repository_cache.version_bytes({key:value for key,value in versions.items() if key not in dropped})
        with TemporaryDirectory(prefix='legacy-form-export-',dir=compiler.work) as temporary, \
                open_cf_records(source,file_backed=True) as read:
            project_file,output = Path(temporary)/'forms.cf',Path(temporary)/'xml'
            replace_records(source,project_file,updates,dropped,file_backed=True)
            generated = compiler._stock_export(project_file,output,platform,allow_partial=True,indexed=False)
            results = {row['logical_key']:row for row in generated['export']['storage']['entries']}
            for key,candidate in candidates.items():
                path,before,appearance = candidate.path,candidate.before,candidate.appearance
                result = results.get(key,{})
                after = None
                if result.get('disposition')=='supported' and path in result.get('outputs',()):
                    payload,root = read_form(module_asset_export.export_path(output,path))
                    source_body = read(key)[1]
                    restored = form_standard_pictures.restore(payload,lambda: source_body)
                    if restored != payload:
                        payload,root = restored,ET.fromstring(restored)
                    try:
                        if appearance is not None:
                            if style_colors is None and form_conditional_appearance.color_style_tokens(
                                    appearance.settings,appearance.scopes):
                                style_colors = form_conditional_appearance.exported_style_colors(directory,rows)
                            payload = form_conditional_appearance.restore(payload,appearance,styles=style_colors)
                            root = ET.fromstring(payload)
                        restored = restore_control_properties(payload,root,candidate.controls,candidate.properties)
                        if restored!=payload:
                            payload,root = restored,ET.fromstring(restored)
                        restored = restore_nested_controls(payload,candidate.controls)
                        if restored!=payload:
                            payload,root = restored,ET.fromstring(restored)
                        restored = form_visual_settings.restore(payload,candidate.visual_settings)
                        if restored!=payload:
                            payload,root = restored,ET.fromstring(restored)
                        restored = restore_root_events(payload,root,source_body)
                        if restored!=payload:
                            payload,root = restored,ET.fromstring(restored)
                        restored = form_layout_properties.restore_xml(payload,root,source_body)
                    except (ValueError,ET.ParseError):
                        restored = None
                    if restored is None:
                        if before is not None:
                            edits[path] = key,before,None
                        continue
                    if restored!=payload:
                        payload,root = restored,ET.fromstring(restored)
                    if before is None:
                        try:
                            verified = verified_attributes(root,source_body)
                        except (ValueError,ET.ParseError):
                            verified = False
                    else:
                        settings = candidate.visual_settings or {}
                        verified = attributes(path,payload,settings)==attributes(path,before,settings)
                    if (verified and valid_output(root,candidate.controls,candidate.properties,source=source_body,
                                                  role_names=role_names)
                            and matches_column_tables(root,candidate.tables)):
                        after = payload
                if before is not None or after is not None:
                    edits[path] = key,before,after
    unavailable = sorted(path for path,(_,_,after) in edits.items() if after is None)
    if unavailable and not allow_partial:
        raise ExportMismatch('Cannot verify whole legacy managed form XML: '+', '.join(unavailable))
    if source_stamp(source)!=stamp:
        raise ValueError('The source CF changed during legacy managed form export')
    aliases = {canonical.removesuffix('.xml')+suffix:prior.removesuffix('.xml')+suffix
               for canonical,prior in report.get('recovered_external_form_paths',{}).items()
               for suffix in (LAYOUT_PATH,MODULE_PATH)}
    index = replace_index(directory,source,{aliases.get(path,path):row for path,row in edits.items()},
                          versions=versions) if indexed and edits else None
    additions = {path:after for path,(_,before,after) in edits.items() if before is None}
    for path in additions:
        module_asset_export.export_path(directory,path)
    if additions:
        write_files(directory,additions,exclusive=True,file_backed=True)
    for path,(key,before,after) in edits.items():
        file = module_asset_export.export_path(directory,path)
        row = rows[key]
        if before is None:
            row['outputs'].append(path)
            if path.endswith(LAYOUT_PATH):
                row.update(disposition='supported',message='Recovered verified Designer form layout')
                storage['failed'] -= 1
                storage['supported'] += 1
            row['outputs'].sort()
            continue
        if after is not None:
            file.write_bytes(after)
            continue
        file.unlink()
        row['outputs'] = [name for name in row['outputs'] if name!=path]
        row.update(disposition='opaque',message='Legacy managed form layout could not be verified')
    storage['supported'] -= len(unavailable)
    storage['opaque'] += len(unavailable)
    report['export']['files_written'] += len(additions)-len(unavailable)
    if report.get('ok') is False and additions:
        failures = storage['failed']
        report.update(ok=not failures,errors=[dict(code='entry_export_failed',
            message=f'{failures} CF storage entries could not be exported')] if failures else [])
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
