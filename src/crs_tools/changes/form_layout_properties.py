"""Preserve measured form properties omitted by the stock XML converter."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape

from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import platform_profiles
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


TITLE = 'ChildItemsTitleLocation'
REQUIRED = 'MarkRequiredComplete'
COLLAPSED_ITEM = 'CollapsedRepresentationItem'
TEXT_INPUT_MODE = 'SpecialTextInputMode'
AUTOFILL_HINT = 'AutofillHint'
TIME_CHOICE_MODE = 'TimeChoiceMode'
TITLE_LOCATIONS = {'0':None,'2':'LeftIfPossible','3':'Top'}
GROUP_TITLE_LOCATIONS = {'0':None,'1':'Left','2':'LeftIfPossible','3':'Top'}
TABLE_REQUIRED_MARKS = {'0':'false','1':'true','2':None}
FIELD_CLASS = '77ffcc29-7f2d-4223-b22f-19666e7250ba'
TABLE_CLASS = '143c00f7-a42d-4cd7-9189-88e4467dc768'
GROUP_CLASS = 'cd5394d0-7dda-4b56-8927-93ccbe967a01'
BUTTON_CLASS = 'a9f3b1ac-f51b-431e-b102-55a69acdecad'
ITEM_ID_CLASS = '02023637-7868-4a5f-8576-835a76e0c9ba'
TABLE_PROPERTIES = frozenset((5,6,7,8,9,10,11,12,14,15,16,19,20))
VISIBLE_DEFAULTS = frozenset(('{0,{0,{"B",0},0}}','{0,{0,{"B",1},0}}'))
ROOT = re.compile(rb'(?:\xef\xbb\xbf)?\{\s*4\s*,\s*\{\s*(55|59)\s*,')
BEFORE_TITLE = frozenset(xml_compare.FORM+name for name in (
    'Title','Width','Height','WindowOpeningMode','EnterKeyBehavior','AutoSaveDataInSettings',
    'SaveDataInSettings','SaveWindowSettings','SettingsStorage','AutoTitle','AutoURL','Group',
    'HorizontalSpacing','VerticalSpacing','ChildItemsWidth','HorizontalAlign','VerticalAlign',
    'AutoFillCheck','Customizable','Enabled','ChildrenAlign',
))
AFTER_REQUIRED = frozenset(forms.Q+name for name in (
    'SearchOnInput','InitialListView','InitialTreeView','InitialRowActivation','RowActionsShowType',
    'Output','HorizontalStretch','VerticalStretch','EnableStartDrag','EnableDrag',
    'FileDragMode','DataPath','BorderColor','RowFilter','ContextMenu','AutoCommandBar',
    'ExtendedTooltip','SearchStringAddition','ViewStatusAddition','SearchControlAddition',
    'Events','ChildItems',
))
INPUT_COMPANIONS = ('ContextMenu','ExtendedTooltip','Events')
AFTER_INPUT_OPTIONS = {
    name:frozenset(forms.Q+tag for tag in (*properties,*INPUT_COMPANIONS))
    for name,properties in (
        (TEXT_INPUT_MODE,(AUTOFILL_HINT,'OnScreenKeyboardReturnKeyText','InputHint','Picture',TIME_CHOICE_MODE)),
        (AUTOFILL_HINT,('InputHint','Picture',TIME_CHOICE_MODE)),
        (TIME_CHOICE_MODE,()),
        ('MultipleValuesHyperlink',('MultipleValueDataPath','MultipleValuePictureDataPath',
                                    TEXT_INPUT_MODE,AUTOFILL_HINT,'InputHint','Picture')),
    )
}
AFTER_PROGRESS_VISIBILITY = frozenset(forms.Q+name for name in (
    'ReadOnly','Title','TitleLocation','Width','Height','AutoMaxWidth','AutoMaxHeight',
    'MinValue','MaxValue','Representation','ShowPercent',*INPUT_COMPANIONS,
))
AFTER_SCALE_VARIANT = frozenset(forms.Q+name for name in (
    'UseForFoldersAndItems','AutoCommandBar','Events','ChildItems','Attributes','Parameters','Commands','CommandInterface',
))
AFTER_CARD_PROPERTY = {
    'ShowAsCard':frozenset(forms.Q+name for name in ('CardPictureAndTitleAlign','ExtendedTooltip','Events')),
    'CardPictureAndTitleAlign':frozenset(forms.Q+name for name in ('ExtendedTooltip','Events')),
}
AFTER_PICTURE_DRAG = frozenset(forms.Q+name for name in ('EnableDrag',*INPUT_COMPANIONS))
AFTER_CALENDAR_BORDER = frozenset(forms.Q+name for name in ('WidthInMonths',*INPUT_COMPANIONS))
AFTER_PLANNER_TITLE = frozenset(forms.Q+name for name in ('Width','Height','DimensionItemHyperlink',*INPUT_COMPANIONS))
AFTER_PLANNER_HYPERLINK = frozenset(forms.Q+name for name in INPUT_COMPANIONS)
AFTER_TABLE_OPTIONS = {
    name:frozenset(forms.Q+tag for tag in (*properties,'AutoRefresh','AutoRefreshPeriod','Period',
        'ChoiceFoldersAndItems','RestoreCurrentRow','TopLevelParent','ShowRoot','AllowRootChoice',
        'UpdateOnDataChange','AllowGettingCurrentRowURL','ContextMenu','AutoCommandBar','ExtendedTooltip','Events','ChildItems'))
    for name,properties in (
        ('MobileDeviceTableType',('CellHyperlinksRepresentation',)),
        ('CellHyperlinksRepresentation',()),
    )
}
GROUP_PROPERTY_ORDER = (
    'Title','Name','TitleTextColor','TitleFont','ToolTip','ToolTipRepresentation','Shortcut','Width','Height',
    'HorizontalStretch','VerticalStretch','GroupHorizontalAlign','GroupVerticalAlign','Group','ChildrenAlign',
    'HorizontalSpacing','VerticalSpacing','HorizontalAlign','VerticalAlign','Behavior','CollapsedRepresentationTitle',
    COLLAPSED_ITEM,'Collapsed','ControlRepresentation','Representation',TITLE,
)
GROUP_BEFORE = {name:frozenset(forms.Q+tag for tag in GROUP_PROPERTY_ORDER[:GROUP_PROPERTY_ORDER.index(name)])
                for name in (COLLAPSED_ITEM,TITLE)}
SUPPORTED_CONTROLS = {
    FIELD_CLASS:(('47','48'),4,6), TABLE_CLASS:(('70','73'),4,5),
    GROUP_CLASS:(('22',),4,6), BUTTON_CLASS:(('34',),3,5),
}


class UnknownNativeValue(ValueError):
    """A verified native slot contains an unmapped property value."""


def root_trailer_slots(visual):
    markers = [index for index in range(max(0,len(visual)-20),len(visual))
               if native.render(visual[index])=='{59,0}']
    if len(markers)!=1 or markers[0]<23:
        raise ValueError('Unverified managed form revision 59 trailer')
    cursor = markers[0]+4
    panels = []
    for _ in range(2):
        flag = native.render(visual[cursor])
        if flag not in ('0','1') or flag=='1' and not isinstance(visual[cursor+1],list):
            raise ValueError('Unverified managed form command bar marker')
        panels.append(cursor)
        cursor += 1+int(flag)
    slot = visual[cursor+4]
    flag = native.render(visual[cursor+5])
    if (flag not in ('0','1')
            or flag=='1' and not isinstance(visual[cursor+6],list)
            or len(visual)-cursor!=8+int(flag)):
        raise ValueError('Unverified managed form child-title location')
    return slot, (*panels,cursor+5)


def title_slot(visual):
    slot,_ = root_trailer_slots(visual)
    if native.render(slot) not in TITLE_LOCATIONS:
        raise UnknownNativeValue('Unknown native form child-title location')
    return slot


def table_slot(row, tail):
    if native.render(row[tail+44])!='1' or native.render(row[tail+50])!='1':
        raise ValueError('Unverified managed form table required-mark setting')
    slot = row[tail+52]
    if native.render(slot) not in TABLE_REQUIRED_MARKS:
        raise UnknownNativeValue('Unknown native form table required-mark setting')
    return slot


def control_identity(row, name_slot):
    identity,name = row[1],row[name_slot]
    if (not isinstance(identity,list) or len(identity)!=2 or native.val(identity[1])!=ITEM_ID_CLASS
            or not isinstance(identity[0],native.Atom) or identity[0].quoted
            or not isinstance(name,native.Atom) or not name.quoted or not native.val(name)):
        raise ValueError('Unverified legacy form control identity')
    number = native.val(identity[0])
    if not number.isascii() or not number.isdecimal() or int(number)<1:
        raise ValueError('Unverified legacy form control number')
    return number,native.val(name)


def table_bounds(row):
    revision = native.render(row[0])
    extra = int(native.render(row[4]))
    if revision not in ('70','73') or extra not in (0,1) or extra and native.render(row[5]) not in VISIBLE_DEFAULTS:
        raise ValueError('Unverified managed form table header')
    identity = control_identity(row,5+extra)
    start = 54+extra
    size = int(native.render(row[start]))
    allowed = TABLE_PROPERTIES if revision=='70' else TABLE_PROPERTIES|{13}
    if not 0<=size<=len(allowed):
        raise ValueError('Unverified managed form table property count')
    end = start+1+2*size
    keys = [int(native.render(item)) for item in row[start+1:end:2]]
    columns = int(native.render(row[end+6]))
    tail = end+7+2*columns
    if (keys!=sorted(set(keys)) or not set(keys)<=allowed
            or tuple(native.render(row[end+i]) for i in (2,4))!=('1','1')
            or not 0<=columns<=200 or len(row)-tail!=(58 if revision=='70' else 65)):
        raise ValueError('Unverified managed form table trailer')
    return revision,identity,start,end,tail


def table_identity_slot(row):
    _,identity,_,_,tail = table_bounds(row)
    return identity,table_slot(row,tail)


def control_rows(visual, *, classes=SUPPORTED_CONTROLS):
    for index,node in enumerate(visual):
        if isinstance(node,list):
            if index and isinstance(visual[index-1],native.Atom):
                cls = native.render(visual[index-1])
                if cls in classes:
                    yield cls,node
            yield from control_rows(node,classes=classes)


def button_offset(row):
    """Return the common button field offset after optional role visibility."""
    extra=len(row)-59
    if (native.render(row[0])!='34' or extra not in (0,1) or native.render(row[3])!=str(extra)
            or extra and not isinstance(row[4],list)):
        raise ValueError('Unverified legacy button layout')
    return extra


def button_command_slots(raw, *, command_atoms=None):
    """Return each unambiguous button identity and its native command selector."""
    slots,seen,duplicates={},set(),set()
    for _,row in control_rows(forms.bundle(raw)[1],classes={BUTTON_CLASS}):
        try:
            offset=button_offset(row)
            number,name=control_identity(row,5+offset)
        except (ValueError,IndexError):
            continue
        if number in seen:
            duplicates.add(number)
        seen.add(number)
        command=row[8+offset]
        if (not isinstance(command,list) or len(command)!=2
                or any(not isinstance(value,native.Atom) or value.quoted for value in command)):
            continue
        code,identity=map(native.val,command)
        if not code.isascii() or not code.isdecimal() or len(code)>10:
            continue
        try:
            oid=str(UUID(identity))
        except ValueError:
            continue
        if oid!=native.ZERO:
            slots[number,name]=int(code),oid
            if command_atoms is not None:
                command_atoms[number,name]=command[1]
    return {key:value for key,value in slots.items() if key[0] not in duplicates}


def usual_group_bag(row):
    extra = int(native.render(row[4]))
    if (native.render(row[0])!='22' or extra not in (0,1)
            or extra and native.render(row[5]) not in VISIBLE_DEFAULTS
            or native.render(row[5+extra])!='5'):
        return None
    bag = row[20+extra]
    count = int(native.render(row[21+extra]))
    if (not isinstance(bag,list) or len(bag)!=42 or native.render(bag[0])!='38'
            or not 0<=count<=200 or len(row)!=30+extra+2*count):
        return None
    return control_identity(row,6+extra),bag


def control_names(rows):
    names = {}
    seen = set()
    for cls,row in rows:
        revisions,offset,name_slot = SUPPORTED_CONTROLS[cls]
        try:
            extra = int(native.render(row[offset]))
            if native.render(row[0]) not in revisions or extra not in (0,1):
                continue
            number,name = control_identity(row,name_slot+extra)
        except (ValueError,IndexError):
            continue
        if number in names or name in seen:
            raise ValueError('Ambiguous managed form control reference')
        names[number] = name
        seen.add(name)
    return {'0':None,**names}


def slots(raw, *, strict=False, resolve_items=False):
    match = ROOT.match(raw)
    if match is None:
        return {}
    try:
        visual = forms.bundle(raw)[1]
    except ValueError:
        if strict:
            raise
        return {}
    result = {}
    if match[1]==b'59':
        try:
            result[None,TITLE] = title_slot(visual),TITLE_LOCATIONS
        except UnknownNativeValue:
            raise
        except (ValueError,IndexError) as error:
            if strict:
                raise ValueError('Unverified compiled managed form title location') from error
    rows = list(control_rows(visual))
    groups = []
    for cls,row in rows:
        try:
            if cls==GROUP_CLASS:
                group = usual_group_bag(row)
                if group is not None:
                    groups.append(group)
                continue
            if cls!=TABLE_CLASS:
                continue
            identity,slot = table_identity_slot(row)
        except UnknownNativeValue:
            raise
        except (ValueError,IndexError):
            # A property can only be written if its exact identity is present.
            continue
        if (identity,REQUIRED) in result:
            raise ValueError('Duplicate managed form table identity')
        result[identity,REQUIRED] = slot,TABLE_REQUIRED_MARKS
    references = (control_names(rows) if groups and (resolve_items or any(
        native.render(bag[40])!='0' for _,bag in groups)) else {'0':None})
    for identity,bag in groups:
        if (identity,TITLE) in result:
            raise ValueError('Duplicate managed form group identity')
        if native.render(bag[39]) not in GROUP_TITLE_LOCATIONS:
            raise UnknownNativeValue('Unknown native group child-title location')
        if native.render(bag[40]) not in references:
            raise UnknownNativeValue('Unknown native collapsed representation item')
        result[identity,COLLAPSED_ITEM] = bag[40],references
        result[identity,TITLE] = bag[39],GROUP_TITLE_LOCATIONS
    return result


def has_explicit_native(raw):
    return bool(native_properties(raw))


def native_properties(raw):
    return {key:value for key,(slot,values) in slots(raw).items()
            if (value:=values[native.render(slot)]) is not None}


def parse(raw):
    xml_compare.document(raw.decode('utf-8-sig'))
    return ET.fromstring(raw)


def xml_owners(root):
    if root.tag!=forms.Q+'Form':
        raise ValueError('Expected managed Form.xml')
    result = {None:root}
    for node in root.iter():
        if node.tag not in (forms.Q+'Table',forms.Q+'UsualGroup'):
            continue
        identity = node.get('id'),node.get('name')
        if identity in result:
            raise ValueError('Duplicate XML form control identity')
        result[identity] = node
    return result


def explicit(owner, name, scopes):
    nodes = owner.findall(forms.Q+name)
    if not nodes:
        return None
    if len(nodes)!=1 or list(nodes[0]) or not nodes[0].text:
        raise ValueError('Invalid managed form property: '+name)
    node, = nodes
    if name==COLLAPSED_ITEM:
        kind = node.get(xml_qnames.XSI+'type')
        if (len(node.attrib)!=1 or kind is None
                or xml_qnames.qname(kind,scopes[node])!=(xml_qnames.XSD,'string')):
            raise ValueError('Expected a typed collapsed representation item name')
    elif node.attrib:
        raise ValueError('Unexpected managed form property attributes: '+name)
    return node.text


def edit_properties(raw, changes):
    """Edit proven scalar properties without reserializing the XML."""
    owners = {}
    for (identity,name),value in changes.items():
        owners.setdefault(identity,{})[name] = value
    parser = expat.ParserCreate(namespace_separator='}')
    parser.namespace_prefixes = True
    stack = []
    insertions = {}
    replacements = {}

    def insert(qname, name, value):
        parts = qname.split('}')
        prefix = parts[2]+':' if len(parts)==3 else ''
        offset = parser.CurrentByteIndex
        line = raw[raw.rfind(b'\n',0,offset)+1:offset]
        indent = b'\n'+line if not line.strip() else b''
        typing = (f' xmlns:xsi="{xml_qnames.XSI[1:-1]}" xmlns:xs="{xml_qnames.XSD}" xsi:type="xs:string"'
                  if name==COLLAPSED_ITEM else '')
        element = f'<{prefix}{name}{typing}>{escape(value)}</{prefix}{name}>'.encode('utf-8')
        insertions.setdefault(offset,[]).append(element+indent)

    def start(qname, attrs):
        replacement = None
        local = qname.split('}')[:2]
        if stack and stack[-1][1]:
            parent,entries,_ = stack[-1]
            tag = '{'+'}'.join(qname.split('}')[:2]) if '}' in qname else qname
            owner_kind = parent.split('}')[:2]
            for name in tuple(entries):
                if tag==forms.Q+name:
                    replacement = parser.CurrentByteIndex,entries.pop(name)
                    continue
                if entries[name] is None or name=='BackColor':
                    continue
                if owner_kind==[forms.Q[1:-1],'UsualGroup']:
                    anchor = tag not in GROUP_BEFORE[name]
                elif name in AFTER_INPUT_OPTIONS:
                    anchor = tag in AFTER_INPUT_OPTIONS[name]
                elif name in AFTER_TABLE_OPTIONS:
                    anchor = tag in AFTER_TABLE_OPTIONS[name]
                elif name=='Visible':
                    anchor = tag in AFTER_PROGRESS_VISIBILITY
                elif name=='EnableStartDrag':
                    anchor = tag in AFTER_PICTURE_DRAG
                elif name=='TitleLocation':
                    anchor = tag in AFTER_PLANNER_TITLE
                elif name=='DimensionItemHyperlink':
                    anchor = tag in AFTER_PLANNER_HYPERLINK
                elif name=='BorderColor':
                    anchor = tag in AFTER_CALENDAR_BORDER
                elif name in AFTER_CARD_PROPERTY:
                    anchor = tag in AFTER_CARD_PROPERTY[name]
                elif name=='ScaleVariant':
                    anchor = tag in AFTER_SCALE_VARIANT
                else:
                    anchor = tag not in BEFORE_TITLE if name==TITLE else tag in AFTER_REQUIRED
                if anchor:
                    insert(parent,name,entries.pop(name))
        entry = None
        if not stack:
            entry = owners.pop(None,None)
        elif len(local)==2 and local[0]==forms.Q[1:-1] and local[1] in (
                'Table','UsualGroup','InputField','ProgressBarField','PictureField','Button','CalendarField','PlannerField'):
            entry = owners.pop((attrs.get('id'),attrs.get('name')),None)
        stack.append((qname,entry,replacement))

    def end(_):
        parent,entries,replacement = stack.pop()
        offset = parser.CurrentByteIndex
        if replacement is not None:
            if raw[offset:offset+2]!=b'</':
                raise ValueError('Cannot edit an empty managed form property')
            start,value = replacement
            if value is None:
                end = raw.index(b'>',offset)+1
                line_start = raw.rfind(b'\n',0,start)+1
                line_end = raw.find(b'\n',end)
                if line_end!=-1 and not raw[line_start:start].strip() and not raw[end:line_end].strip():
                    start,end = line_start,line_end+1
                replacements[start] = end,b''
            else:
                replacements[raw.index(b'>',start)+1] = offset,escape(value).encode('utf-8')
        if entries:
            if None in entries.values() or 'BackColor' in entries:
                raise ValueError('Cannot locate a managed form property to edit')
            if raw[offset:offset+2]!=b'</':
                raise ValueError('Cannot restore managed form property in an empty element')
            for name,value in entries.items():
                insert(parent,name,value)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw,True)
    if owners or sum(map(len,insertions.values()))+len(replacements)!=len(changes):
        raise ValueError('Cannot locate managed form property')
    parts = []
    previous = 0
    for offset in sorted(insertions.keys()|replacements.keys()):
        parts.append(raw[previous:offset])
        parts.extend(insertions.get(offset,()))
        previous,content = replacements.get(offset,(offset,b''))
        parts.append(content)
    parts.append(raw[previous:])
    return b''.join(parts)


def restore_xml(raw, root, source):
    additions = {}
    available = slots(source)
    if not available:
        return raw
    scopes = None
    if COLLAPSED_ITEM.encode() in raw:
        root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    owners = xml_owners(root)
    for (identity,name),(slot,values) in available.items():
        expected = values[native.render(slot)]
        if identity not in owners:
            if expected is not None:
                raise ValueError('The exporter omitted an owner of a measured managed form property: '+name)
            continue
        actual = explicit(owners[identity],name,scopes)
        if actual==expected:
            continue
        if actual is not None:
            raise ValueError('Exported value differs from the native form property: '+name)
        additions[identity,name] = expected
    return edit_properties(raw,additions) if additions else raw


def explicit_properties(raw):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes = xml_namespaces.parse(text)
    targets = {}
    for identity,owner in xml_owners(root).items():
        if owner.tag==forms.Q+'UsualGroup':
            names = COLLAPSED_ITEM,TITLE
        else:
            names = (TITLE if identity is None else REQUIRED,)
        for name in names:
            value = explicit(owner,name,scopes)
            if value is not None:
                targets[identity,name] = value
    return targets


def apply_xml(raw, targets):
    available = slots(raw,strict=(None,TITLE) in targets,
                      resolve_items=any(name==COLLAPSED_ITEM for _,name in targets))
    edits = []
    for (identity,name),value in targets.items():
        if (identity,name) not in available:
            raise ValueError('No verified compiled native form property: '+name)
        slot,values = available[identity,name]
        if name==REQUIRED:
            value = {'0':'false','1':'true'}.get(value,value)
        replacement = next((code for code,expected in values.items() if expected==value),None)
        if replacement is None:
            raise ValueError('Unsupported managed form property value: '+name+'='+value)
        if replacement!=native.render(slot):
            edits.append((slot.start,slot.end,replacement))
    return splice(raw,raw.decode('utf-8-sig'),edits) if edits else raw


def declaration_stream(raw):
    from crs_tools.exports.export_coverage import Q

    owner = parse(raw)
    if owner.tag!=Q+'MetaDataObject' or len(owner)!=1 or owner[0].tag not in (Q+'Form',Q+'CommonForm'):
        raise ValueError('Expected owner declaration for managed form')
    return str(UUID(owner[0].get('uuid','')))+'.0'


def normalize_compiled(inputs, output, platform):
    from crs_tools.formats.cf_records import open_cf_records, replace_records

    if not platform_profiles.legacy(platform):
        return
    declarations = {}
    for path in Path(inputs).rglob('Ext/Form.xml'):
        if path.stat().st_size>limits.get('export_file_bytes'):
            raise ValueError('Oversized managed form XML: '+str(path))
        raw = path.read_bytes()
        if not any(name.encode() in raw for name in (TITLE,REQUIRED,COLLAPSED_ITEM)):
            continue
        targets = explicit_properties(raw)
        if not targets:
            continue
        owner_dir = path.parent.parent
        stream = declaration_stream(owner_dir.with_name(owner_dir.name+'.xml').read_bytes())
        if stream in declarations:
            raise ValueError('Duplicate managed form declaration: '+str(path))
        declarations[stream] = targets
    if not declarations:
        return
    updates = {}
    with open_cf_records(output,file_backed=True) as read:
        versions = cf_versions.versions(read('versions')[1])
        for key,targets in declarations.items():
            raw = read(key)[1]
            patched = apply_xml(raw,targets)
            if patched!=raw:
                updates[key] = patched
                versions[key] = str(uuid4())
    if updates:
        updates['versions'] = cf_versions.version_bytes(versions)
        with TemporaryDirectory(prefix='form-properties-',dir=Path(output).parent) as temporary:
            candidate = Path(temporary)/'normalized.cf'
            replace_records(output,candidate,updates,file_backed=True)
            candidate.replace(output)
