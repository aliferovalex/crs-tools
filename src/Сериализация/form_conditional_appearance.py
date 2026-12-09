"""Read and prepare verified conditional rules in the form's native settings."""

from __future__ import annotations

from base64 import b64decode, b64encode
from collections import ChainMap
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import UUID
from xml.etree import ElementTree as ET

import native_collections
import native_form_reader as forms
import native_metadata as native
from metadata_identifiers import value_type_id
import xml_compare
import xml_metadata_references
import xml_namespaces
import xml_qnames


SETTINGS = '{http://v8.1c.ru/8.1/data-composition-system/settings}'
CORE = 'http://v8.1c.ru/8.1/data-composition-system/core'
DATA_CORE = '{http://v8.1c.ru/8.1/data/core}'
ENTERPRISE = 'http://v8.1c.ru/8.1/data/enterprise'
TYPE = xml_qnames.XSI+'type'
STORAGE = SETTINGS+'conditionalAppearance'
APPEARANCE = forms.Q+'ConditionalAppearance'
APPEARANCE_TOKEN = b'ConditionalAppearance'
REJECTION = 'OpaqueDcsFormAttributesConditionalAppearance'
OVERLAY_REJECTION = 'unsupported Form Attributes conditional-appearance tail payload'
BASE64_MARKER = '{#base64:'
BOOLEAN = (xml_qnames.XSD,'boolean')
TEXT = (xml_qnames.XSD,'string')
NUMBER = (xml_qnames.XSD,'decimal')
DATE_TIME = (xml_qnames.XSD,'dateTime')
ACCOUNT_TYPE = (ENTERPRISE,'AccountType')
ENUM_VALUES = {
    BOOLEAN:frozenset(('true','false')),
    ACCOUNT_TYPE:frozenset(('ActivePassive','Active','Passive')),
}
OPERAND_TYPES = frozenset((*ENUM_VALUES,TEXT,NUMBER,DATE_TIME))
COMPARISON_TYPES = {
    **dict.fromkeys(('Equal','NotEqual'),OPERAND_TYPES),
    **dict.fromkeys(('Less','LessOrEqual','Greater','GreaterOrEqual'),frozenset((NUMBER,DATE_TIME))),
    **dict.fromkeys(('Contains','NotContains'),frozenset((TEXT,))),
}
NO_OPERAND = frozenset(('Filled','NotFilled'))
QUALIFIERS = {TEXT:DATA_CORE+'StringQualifiers',NUMBER:DATA_CORE+'NumberQualifiers',
              DATE_TIME:DATA_CORE+'DateQualifiers'}
NATIVE_SCALARS = {'B':(BOOLEAN,1),'D':(DATE_TIME,1),'S':(TEXT,3),'N':(NUMBER,4)}
DECIMAL = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)')
LOCAL_DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}')
FILTER_GROUPS = frozenset(('AndGroup','OrGroup','NotGroup'))
UI = 'http://v8.1c.ru/8.1/data/ui'
LOGFORM = 'http://v8.1c.ru/8.2/managed-application/logform'
PALETTE = UI+'/colors/palette'
WEB_COLORS = UI+'/colors/web'
SYSTEM_FONTS = UI+'/fonts/system'
STYLE_FONTS = UI+'/style'
RGB = re.compile(r'#[0-9a-fA-F]{6}')
FONT_FLAGS = frozenset(('bold','italic','underline','strikeout'))
CELL_MARKS = frozenset(('ShapeUnderTextOval','IconCircle'))
APPEARANCE_TYPES = {
    'Видимость':BOOLEAN, 'Доступность':BOOLEAN, 'Отображать':BOOLEAN,
    'ТипОтметки':(LOGFORM,'TableCellMarkType'), 'Шрифт':(UI,'Font'),
    'ЦветФона':(UI,'Color'), 'ЦветТекста':(UI,'Color'),
}


@dataclass(frozen=True)
class Projection:
    stream: bytes
    settings: ET.Element
    scopes: dict


@dataclass(frozen=True)
class FormRules:
    layout: list
    scopes: dict
    section: ET.Element | None
    controls: frozenset
    attributes: ET.Element


def storage(table, count):
    """Locate the original binding count and decoded settings after the sub-tables."""
    tail = table[2+count:]
    if not tail:
        return None
    subtables = int(native.render(tail[0]))
    if not 0<=subtables<len(tail)-1:
        raise ValueError('Unverified form attribute sub-table count')
    offset = 1+subtables
    bindings = int(native.render(tail[offset]))
    if bindings<0 or len(tail)!=3+subtables+4*bindings:
        raise ValueError('Unverified form conditional appearance bindings')
    payload = native.render(tail[-1])
    if not payload.startswith(BASE64_MARKER) or not payload.endswith('}'):
        if bindings:
            raise ValueError('Form conditional appearance storage is missing')
        return None
    encoded = payload.removeprefix(BASE64_MARKER).removesuffix('}')
    text = b64decode(''.join(encoded.split()),validate=True).decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes = xml_namespaces.parse(text)
    sections = root.findall(STORAGE)
    if (root.tag!=SETTINGS+'Settings' or len(sections)>1
            or bool(bindings)!=bool(sections and len(sections[0]))
            or sections and any(node.tag!=SETTINGS+'item' for node in sections[0])):
        raise ValueError('Unverified native form conditional appearance')
    section = sections[0] if sections and len(sections[0]) else None
    return tail[offset:],root,scopes,section


def chain(value):
    if not isinstance(value,list) or not value or native.render(value[0])!=str(len(value)-1):
        raise ValueError('Unverified conditional appearance binding chain')
    for step in value[1:]:
        if not isinstance(step,list) or len(step) not in (1,2):
            raise ValueError('Unverified conditional appearance binding segment')
        int(native.render(step[0]))
        if len(step)==2:
            UUID(native.render(step[1]))
    return tuple(native.render(step) for step in value[1:])


def binding_paths(block):
    result = {}
    for start in range(1,len(block)-1,4):
        source,resolved,field,owner = block[start:start+4]
        if any(not isinstance(node,native.Atom) or not node.quoted or not native.val(node) for node in (source,resolved)):
            raise ValueError('Unverified conditional appearance binding path')
        name = native.val(source)
        field_path,owner_path = chain(field),chain(owner)
        if (name in result or len(field_path)!=len(name.split('.'))
                or len(field_path)!=len(native.val(resolved).split('.'))
                or field_path[:-1]!=owner_path):
            raise ValueError('Unverified conditional appearance binding ownership')
        result[name] = block[start:start+4]
    return result


def operand_valid(kind, text):
    if kind==TEXT:
        return True
    if kind==NUMBER:
        return text is not None and DECIMAL.fullmatch(text) is not None
    if kind==DATE_TIME:
        if text is None or LOCAL_DATE.fullmatch(text) is None:
            return False
        try:
            datetime.fromisoformat(text)
        except ValueError:
            return False
        return True
    return text in ENUM_VALUES.get(kind,())


def filter_comparisons(filter_node, scopes, *, strict=False):
    """Validate the filter and collect comparison signatures in document order."""
    if filter_node.attrib or not len(filter_node):
        return None
    comparisons = []
    pending = list(reversed(filter_node))
    while pending:
        item = pending.pop()
        if item.tag!=SETTINGS+'item' or set(item.attrib)!={TYPE}:
            return None
        kind = xml_qnames.qname(item.get(TYPE),scopes[item])
        if kind==(SETTINGS[1:-1],'FilterItemGroup'):
            if len(item)<2:
                return None
            group = item[0]
            if (group.tag!=SETTINGS+'groupType' or group.attrib or len(group)
                    or group.text not in FILTER_GROUPS):
                return None
            pending.extend(reversed(item[1:]))
            continue
        if kind!=(SETTINGS[1:-1],'FilterItemComparison') or len(item) not in (2,3):
            return None
        field,operation = item[:2]
        if (field.tag!=SETTINGS+'left' or operation.tag!=SETTINGS+'comparisonType'
                or set(field.attrib)!={TYPE} or len(field) or not field.text
                or xml_qnames.qname(field.get(TYPE),scopes[field])!=(CORE,'Field')
                or operation.attrib or len(operation)):
            return None
        operand_type = None
        if operation.text in COMPARISON_TYPES and len(item)==3:
            right = item[2]
            if right.tag!=SETTINGS+'right' or set(right.attrib)!={TYPE} or len(right):
                return None
            operand_type = xml_qnames.qname(right.get(TYPE),scopes[right])
            if operand_type not in OPERAND_TYPES:
                return None
            if operand_type not in COMPARISON_TYPES[operation.text] or not operand_valid(operand_type,right.text):
                if strict:
                    raise ValueError('Invalid conditional appearance operand for '+field.text)
                return None
        elif operation.text not in NO_OPERAND or len(item)!=2:
            return None
        comparisons.append((field.text,operation.text,operand_type))
    return comparisons


def rule_comparisons(settings, scopes, *, strict=False):
    """Accept only witnessed rule shapes and portable typed XML values."""
    if settings.attrib:
        return None
    comparisons = []
    for rule in settings:
        if tuple(node.tag for node in rule)!=(SETTINGS+'selection',SETTINGS+'filter',SETTINGS+'appearance'):
            return None
        rule_fields = filter_comparisons(rule[1],scopes,strict=strict)
        if rule_fields is None:
            return None
        comparisons.extend(rule_fields)
    accepted_styles = color_style_tokens(settings,scopes)
    if any((node.text or '').lstrip().startswith(('0:','1:','style:'))
           and node not in accepted_styles
           for rule in settings for node in rule[2].iter()):
        if strict:
            raise ValueError('Conditional appearance requires a verified style reference')
        return None
    return comparisons


def predicate_paths(settings, scopes):
    comparisons = rule_comparisons(settings,scopes)
    return None if comparisons is None else {field for field,_,_ in comparisons}


def inspect(raw):
    body = forms.bundle(raw)
    current = storage(body[3],len(forms.attribute_entries(body)))
    return current if verified_bindings(current) else None


def verified_bindings(current):
    if current is None or current[3] is None:
        return False
    block,_,scopes,settings = current
    wanted = predicate_paths(settings,scopes)
    return bool(wanted) and wanted==binding_paths(block).keys()


def has_verified_rules(raw):
    try:
        return inspect(raw) is not None
    except (ValueError,ET.ParseError):
        return False


def project(raw):
    """Remove only the verified settings from a temporary form stream."""
    current = inspect(raw)
    if current is None:
        return None
    block,root,scopes,settings = current
    root.remove(settings)
    document = xml_namespaces.render(root,'',scopes).encode('utf-8-sig')
    replacement = '0,'+BASE64_MARKER+b64encode(document).decode('ascii')+'}'
    projected = native_collections.splice(raw,raw.decode('utf-8-sig'),[(block[0].start,block[-1].end,replacement)])
    return Projection(projected,settings,scopes)


def restore(raw, projection, *, styles=None):
    """Publish the original settings in the rendered form's attribute section."""
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    sections = root.findall(forms.Q+'Attributes')
    if root.tag!=forms.Q+'Form' or len(sections)!=1 or sections[0].find(APPEARANCE) is not None:
        raise ValueError('Cannot locate form attributes for verified conditional appearance')
    readable, rule_scopes = translate_colors(projection.settings,projection.scopes,styles,to_native=False)
    section = ET.Element(APPEARANCE)
    section.extend(readable)
    attributes, = sections
    (start,end), = xml_compare.element_spans(raw,root,{attributes}).values()
    closing = raw.rfind(b'</',start,end)
    if closing<0:
        raise ValueError('Form conditional appearance requires declared native attributes')
    fragment = xml_namespaces.render(section,'',dict(scopes)|dict(rule_scopes)).encode('utf-8')
    return raw[:closing]+fragment+raw[closing:]


def project_xml(raw):
    """Remove only the attribute rule section without reserializing the whole form."""
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root = ET.fromstring(text)
    sections = root.findall(forms.Q+'Attributes/'+APPEARANCE)
    if root.tag!=forms.Q+'Form' or len(sections)>1:
        raise ValueError('Unverified conditional appearance XML')
    if not sections:
        return raw
    (start,end), = xml_compare.element_spans(raw,root,set(sections)).values()
    line_start = raw.rfind(b'\n',0,start)+1
    line_end = raw.find(b'\n',end)
    if line_end!=-1 and not raw[line_start:start].strip() and not raw[end:line_end].strip():
        start,end = line_start,line_end+1
    return raw[:start]+raw[end:]


def projected_settings(body):
    current = storage(body[3],len(forms.attribute_entries(body)))
    if current is None or current[3] is not None:
        raise ValueError('Compiled layout requires verifiable projected settings')
    block, root, scopes, _ = current
    if not len(root) and not (root.text or '').strip():
        root.text = None
    return block, xml_compare.canonical(root,scopes)


def compiler_base(raw):
    """Use a projected source or an already empty, verified settings record."""
    projection = project(raw)
    if projection is not None:
        return projection.stream
    projected_settings(forms.bundle(raw))
    return raw


def bound_attribute_rows(body, roots, added_columns):
    """Prove the declared roots and their separately stored columns."""
    entries = forms.attribute_entries(body)
    identities = forms.attribute_identities(entries)
    rows = {}
    for entry, (_, name) in zip(entries,identities):
        key = native.render(entry[1]),name
        if key not in roots:
            continue
        if name in added_columns and forms.single_reference_id(entry[5])==value_type_id('ValueTable'):
            columns = forms.counted_rows(entry,13,'columns')
            retained = [row for row in columns if native.val(row[3]) not in added_columns[name]]
            entry = [*entry[:13],native.atom(len(retained)),*retained,*entry[14+len(columns):]]
        rows[key] = native.render(entry)
    if rows.keys()!=roots:
        raise ValueError('Compiled layout changed native attribute bindings')
    bound_ids = {identity for identity, _ in roots}
    columns = [native.render(group) for identity, group in forms.additional_column_groups(body,len(entries))
               if identity in bound_ids]
    return rows, columns


def compose_layout(projected, compiled, updated, *, changed_sections=(), retained_paths=None, added_fields=()):
    """Take a compiled layout only when its original rule bindings can be retained."""
    before, after = forms.bundle(projected), forms.bundle(compiled)
    interface_slots = {4,5}.intersection(changed_sections)
    allowed = {1,3}|interface_slots
    if len(before)!=len(after) or any(
            native.render(left)!=native.render(right)
            for index,(left,right) in enumerate(zip(before,after)) if index not in allowed):
        raise ValueError('Projected compiler changed unrequested native form fields')

    before_block, before_settings = projected_settings(before)
    after_block, after_settings = projected_settings(after)
    if before_settings!=after_settings:
        raise ValueError('Compiled layout changed other native form settings')
    current = forms.bundle(updated)
    text = updated.decode('utf-8-sig')
    table = current[3]
    edits = [(current[index].start,current[index].end,native.render(after[index]))
             for index in sorted({1}|interface_slots)]
    before_rows = list(map(native.render,before[3][:-len(before_block)]))
    after_rows = list(map(native.render,after[3][:-len(after_block)]))
    if before_rows!=after_rows:
        current_block, _, _, _ = storage(table,len(forms.attribute_entries(current)))
        bindings = binding_paths(current_block)
        if retained_paths is not None:
            bindings = {name:binding for name,binding in bindings.items() if name in retained_paths}
        roots = {(chain(binding[2])[0],name.split('.')[0]) for name,binding in bindings.items()}
        added_columns = {}
        for field in added_fields:
            owner,sep,column = field.partition('.')
            if sep:
                added_columns.setdefault(owner,set()).add(column)
        if roots and bound_attribute_rows(before,roots,added_columns)!=bound_attribute_rows(after,roots,added_columns):
            raise ValueError('Compiled layout changed native attribute bindings')
        compiled_text = compiled.decode('utf-8-sig')
        prefix = compiled_text[after[3].start:after_block[0].start]
        edits.append((table.start,current_block[0].start,prefix))
    return native_collections.splice(updated,text,edits)


def detached(raw):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes = xml_namespaces.parse(text)
    sections = root.findall(forms.Q+'Attributes')
    if root.tag!=forms.Q+'Form' or len(sections)!=1:
        return None
    attributes, = sections
    conditions = attributes.findall(APPEARANCE)
    if len(conditions)>1:
        return None
    section = conditions[0] if conditions else None
    if section is not None:
        attributes.remove(section)
    controls = frozenset(node.get('name') for node in root.findall('.//'+forms.Q+'ChildItems/*')
                         if node.get('name') and node.get('id','').isdecimal())
    return FormRules(xml_compare.canonical(root,scopes),scopes,section,controls,attributes)


def right_operands(rule):
    return rule[1].iter(SETTINGS+'right')


def rule_template(rule, scopes):
    # The source and target predicates have already passed predicate_paths.
    # Keep the operand type in the proof and ignore only its allowed value.
    operands = [(right,right.text) for right in right_operands(rule)]
    for right,_ in operands:
        right.text = None
    try:
        return xml_compare.canonical(rule,scopes)
    finally:
        for right,value in operands:
            right.text = value


def appearance_parameters(section, scopes):
    """Index unambiguous SettingsParameterValue records by their 1C names."""
    if section.attrib or (section.text or '').strip() or not len(section):
        return None
    result = {}
    for item in section:
        if (item.tag!='{'+CORE+'}item' or set(item.attrib)!={TYPE}
                or xml_qnames.qname(item.get(TYPE),scopes[item])!=(SETTINGS[1:-1],'SettingsParameterValue')
                or tuple(node.tag for node in item)!=('{'+CORE+'}parameter','{'+CORE+'}value')
                or any((node.tail or '').strip() for node in (item,*item)) or (item.text or '').strip()):
            return None
        parameter,value = item
        name = parameter.text
        if parameter.attrib or len(parameter) or not name or name in result:
            return None
        result[name] = item,value
    return result


def color_style_tokens(settings, scopes):
    """Read the typed slots that can hold native or named StyleItem colors."""
    result = {}
    for rule in settings:
        appearance = rule.find(SETTINGS+'appearance')
        if appearance is None:
            continue
        for _,value in (appearance_parameters(appearance,scopes) or {}).values():
            if len(value) or set(value.attrib)!={TYPE} or xml_qnames.qname(value.get(TYPE),scopes[value])!=(UI,'Color'):
                continue
            text = value.text or ''
            if text.startswith('0:'):
                result[value] = True,str(UUID(text[2:]))
            elif ':' in text and not text.startswith('1:'):
                prefix,_,name = text.partition(':')
                if name and scopes[value].get(prefix)==STYLE_FONTS:
                    result[value] = False,name
    return result


def translate_colors(section, scopes, styles, *, to_native):
    tokens = color_style_tokens(section,scopes)
    if not tokens:
        return section,scopes
    styles = styles or {}
    lookup = {name:oid for oid,name in styles.items()} if to_native else styles
    copy = deepcopy(section)
    translated = {}
    for source,target in zip(section.iter(),copy.iter()):
        translated[target] = scopes[source]
        if source not in tokens:
            continue
        native_value,identity = tokens[source]
        if native_value==to_native or identity not in lookup:
            raise ValueError('Conditional appearance requires a verified StyleItem color: '+identity)
        if to_native:
            target.text = '0:'+lookup[identity]
        else:
            target.text = 'style:'+lookup[identity]
            translated[target] = {**scopes[source],'style':STYLE_FONTS}
    return copy,translated


def native_style_ids(body):
    """Read dependency UUIDs held in the decoded conditional settings."""
    try:
        entries = forms.attribute_entries(body)
        current = storage(body[3],len(entries))
        if current is None or current[3] is None:
            return set()
        return {value for internal,value in color_style_tokens(current[3],current[2]).values()
                if internal and value!=native.ZERO}
    except (ValueError,ET.ParseError):
        return set()


def xml_style_references(raw):
    if APPEARANCE_TOKEN not in raw:
        return set()
    form = detached(raw)
    if form is None or form.section is None:
        return set()
    return set(color_style_tokens(form.section,form.scopes).values())


def xml_uses_style_colors(raw):
    return bool(xml_style_references(raw))


def style_colors(files):
    """Index registered StyleItem color declarations in a verified export."""
    md = '{'+xml_namespaces.MD+'}'
    names = {}
    ids = set()
    for path in files:
        if not path.startswith('StyleItems/') or not path.endswith('.xml') or path.count('/')!=1:
            continue
        raw = files[path]
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            raise ValueError('Unsafe StyleItem declaration: '+path)
        root = ET.fromstring(raw)
        if root.tag!=md+'MetaDataObject' or len(root)!=1 or root[0].tag!=md+'StyleItem':
            raise ValueError('Invalid StyleItem declaration: '+path)
        oid = str(UUID(root[0].get('uuid','')))
        props = root[0].find(md+'Properties')
        name = None if props is None else props.findtext(md+'Name')
        if name!=Path(path).stem or oid in ids or name.casefold() in names:
            raise ValueError('Ambiguous StyleItem declaration: '+path)
        ids.add(oid)
        names[name.casefold()] = (oid,name,props.findtext(md+'Type'))
    return {oid:name for oid,name,kind in names.values() if kind=='Color'}


def exported_style_colors(directory, rows):
    """Use only style declarations bound to supported native export records."""
    from module_asset_export import owner_declaration

    files = {}
    for oid,row in rows.items():
        if row.get('disposition')!='supported':
            continue
        for path in row.get('outputs',()):
            if path.startswith('StyleItems/') and path.count('/')==1 and path.endswith('.xml'):
                actual = owner_declaration(directory,path,oid)
                if actual is None or actual[0]!='StyleItem':
                    raise ValueError('Unverified StyleItem export: '+path)
                files[path] = (directory/path).read_bytes()
    return style_colors(files)


def frozen_style_files(data, frozen):
    from partial_compilation import frozen_file

    return {path:frozen_file(frozen,path,row).read_bytes() for path,row in data['files'].items()
            if path.startswith('StyleItems/') and path.count('/')==1 and path.endswith('.xml')}


@lru_cache(maxsize=1)
def appearance_colors():
    catalog = json.loads(Path(__file__).with_name('form_appearance_colors.json').read_text(encoding='utf-8'))
    return {PALETTE:frozenset(catalog['palette']),WEB_COLORS:frozenset(catalog['web'])}


def portable_appearance_value(name, value, scopes, styles):
    kind = APPEARANCE_TYPES.get(name)
    if kind is None or len(value) or TYPE not in value.attrib or xml_qnames.qname(value.get(TYPE),scopes)!=kind:
        return False
    attributes = set(value.attrib)-{TYPE}
    text = value.text
    if kind==(UI,'Font'):
        if (text or '').strip() or not {'ref','kind'}<=attributes:
            return False
        font = xml_qnames.qname(value.get('ref'),scopes)
        flags = attributes-{'ref','kind'}
        if value.get('kind')=='StyleItem':
            return font==(STYLE_FONTS,'SmallTextFont') and not flags
        return (value.get('kind')=='WindowsFont' and font==(SYSTEM_FONTS,'DefaultGUIFont')
                and flags<=FONT_FLAGS and all(operand_valid(BOOLEAN,value.get(flag)) for flag in flags))
    if attributes or text is None:
        return False
    if kind==BOOLEAN:
        return operand_valid(kind,text)
    if kind==(LOGFORM,'TableCellMarkType'):
        return text in CELL_MARKS
    if RGB.fullmatch(text):
        return True
    namespace,color_name = xml_qnames.qname(text,scopes)
    if namespace==STYLE_FONTS:
        return color_name in styles.values()
    return color_name in appearance_colors().get(namespace,())


def check_appearance(rules, source, source_scopes, target, styles):
    witnessed = [xml_compare.canonical(rule[2],source_scopes) for rule in source]
    for rule in rules:
        appearance = rule[2]
        if rule.attrib or rule[0].attrib or not len(rule[0]):
            raise ValueError('Unverified conditional appearance selection')
        for item in rule[0]:
            if (item.tag!=SETTINGS+'item' or item.attrib or len(item)!=1
                    or item[0].tag!=SETTINGS+'field' or item[0].attrib or len(item[0])
                    or item[0].text not in target.controls):
                raise ValueError('Conditional appearance selection must name an existing form control')
        if xml_compare.canonical(appearance,target.scopes) in witnessed:
            continue
        parameters = appearance_parameters(appearance,target.scopes)
        selection = xml_compare.canonical(rule[0],target.scopes)
        prior = [appearance_parameters(previous[2],source_scopes) or {} for previous in source
                 if xml_compare.canonical(previous[0],source_scopes)==selection]
        if parameters is None or any(
                not portable_appearance_value(name,value,target.scopes[value],styles)
                and not any(name in entries and xml_compare.canonical(entries[name][0],source_scopes)
                            ==xml_compare.canonical(item,target.scopes) for entries in prior)
                for name,(item,value) in parameters.items()):
            raise ValueError('Conditional appearance changed a predicate or appearance parameter')


def declared_type(node, scopes):
    types = node.findall(forms.Q+'Type')
    if len(types)!=1 or not len(types[0]) or types[0][0].tag!=DATA_CORE+'Type':
        return None
    type_node = types[0][0]
    if type_node.attrib or len(type_node) or not type_node.text:
        return None
    kind = xml_qnames.qname(type_node.text,scopes[type_node])
    if len(types[0])==1 or (len(types[0])==2 and types[0][1].tag==QUALIFIERS.get(kind)):
        return kind
    return None


def declared_field(parent, path, name, number, field_type, scopes):
    nodes = [node for node in parent.findall(path) if node.get('name')==name or node.get('id')==number]
    if len(nodes)!=1 or nodes[0].get('name')!=name or nodes[0].get('id')!=number:
        raise ValueError('Conditional appearance field ID differs from the native declaration: '+name)
    if declared_type(nodes[0],scopes)!=field_type:
        raise ValueError('Conditional appearance field type differs from the native declaration: '+name)
    return nodes[0]


def local_declarations(form):
    """Index paths supported by the native local binding format."""
    declarations = {}
    for attribute in form.attributes.findall(forms.Q+'Attribute'):
        name = attribute.get('name')
        number = attribute.get('id')
        kind = declared_type(attribute,form.scopes)
        if not name or not number:
            continue
        declarations[name] = (number,kind)
        if kind==(DATA_CORE[1:-1],'ValueTable'):
            for column in attribute.findall(forms.Q+'Columns/'+forms.Q+'Column'):
                if column.get('name') and column.get('id'):
                    declarations[name+'.'+column.get('name')] = (column.get('id'),declared_type(column,form.scopes))
    return declarations


def compiled_rule_fields(original, target):
    if APPEARANCE_TOKEN not in target:
        return frozenset(),frozenset()
    before, after = detached(original),detached(target)
    if before is None or after is None or after.section is None:
        return frozenset(),frozenset()
    compared = rule_comparisons(after.section,after.scopes)
    if not compared:
        return frozenset(),frozenset()
    wanted = frozenset(field for field,_,_ in compared)
    old, new = local_declarations(before),local_declarations(after)
    occupied = {(field.rpartition('.')[0],identity[0]) for field,identity in old.items()}
    added = set()
    for field in wanted & (new.keys()-old.keys()):
        owner = field.rpartition('.')[0]
        number,kind = new[field]
        if (kind in OPERAND_TYPES and (owner,number) not in occupied
                and (owner not in old or old[owner]==new.get(owner))
                and (not owner or owner in old or ('',new[owner][0]) not in occupied)):
            added.add(field)
    return frozenset(added),wanted


def native_scalar_type(pattern):
    kind = NATIVE_SCALARS.get(forms.scalar_type(pattern))
    if (kind is not None and native.render(pattern[0])=='"Pattern"' and len(pattern[1])==kind[1]
            and pattern[1][0].quoted
            and all(isinstance(part,native.Atom) and not part.quoted
                    and native.val(part).isascii() and native.val(part).isdecimal() for part in pattern[1][1:])):
        return kind[0]
    return ACCOUNT_TYPE if forms.single_reference_id(pattern)==value_type_id('AccountType') else None


def local_binding(body, entries, attribute, identity, field, declarations, operands):
    """Verify a local field in the source stream and both XML declarations."""
    parts = field.split('.')
    descendants = [(xml.attributes,xml.scopes) for xml in declarations]
    number,name = identity
    owner = []
    field_row = attribute
    path = forms.Q+'Attribute'
    if len(parts)==2 and forms.single_reference_id(attribute[5])==value_type_id('ValueTable'):
        descendants = [(declared_field(parent,path,name,number,(DATA_CORE[1:-1],'ValueTable'),scopes),scopes)
                       for parent,scopes in descendants]
        owner = [[native.atom(number)]]
        name = parts[1]
        columns = [row for additional,row in forms.column_entries(body,attribute,len(entries)) if not additional]
        matches = [row for row in columns if len(row)>5 and native.render(row[0])=='5'
                   and isinstance(row[3],native.Atom) and row[3].quoted and native.val(row[3])==name]
        if len(matches)!=1:
            return None
        field_row, = matches
        number = native.render(field_row[1])
        if not number.isascii() or not number.isdecimal() or sum(
                len(row)>1 and native.render(row[1])==number for row in columns)!=1:
            raise ValueError('Conditional appearance column ID is unverified: '+field)
        path = forms.Q+'Columns/'+forms.Q+'Column'
    elif len(parts)!=1:
        return None
    field_type = native_scalar_type(field_row[5])
    if field_type is None:
        return None
    for parent,scopes in descendants:
        declared_field(parent,path,name,number,field_type,scopes)
    if operands-{None,field_type}:
        raise ValueError('Conditional appearance operand type differs from the field type: '+field)
    steps = owner+[[native.atom(number)]]
    return [native.atom(field,True),native.atom(field,True),
            [native.atom(len(steps)),*steps],[native.atom(len(owner)),*owner]]


def edit_operands(payload, root, original, original_scopes, target, target_scopes):
    """Keep the stored XML spelling when only verified operand values change."""
    if target is None or len(original) != len(target):
        return None
    replacements = {}
    for before, after in zip(original, target):
        if rule_template(before,original_scopes)!=rule_template(after,target_scopes):
            return None
        for old,new in zip(right_operands(before),right_operands(after)):
            if old.text!=new.text:
                # The settings renderer preserves literal whitespace and XML entities.
                if xml_qnames.qname(new.get(TYPE),target_scopes[new])==TEXT:
                    return None
                replacements[old] = new.text
    if not replacements:
        return None
    encoded = native.render(payload).removeprefix(BASE64_MARKER).removesuffix('}')
    document = b64decode(''.join(encoded.split()), validate=True)
    return xml_metadata_references.replace_values(document, root, replacements)


def edit_rules(raw, original, target, *, allow_layout_change=False, compiled_fields=(), source_styles=None, target_styles=None):
    """Apply verified rule edits using the original binding records."""
    if not any(APPEARANCE_TOKEN in xml for xml in (original,target)):
        return None
    try:
        body = forms.bundle(raw)
        entries = forms.attribute_entries(body)
        accepted = storage(body[3],len(entries))
        if accepted is None or accepted[3] is not None and not verified_bindings(accepted):
            return None
    except (ValueError,ET.ParseError):
        return None
    old = detached(original)
    new = detached(target)
    if old is None or new is None or (not allow_layout_change and old.layout!=new.layout):
        return None
    block,root,scopes,source = accepted
    readable, readable_scopes = ((),scopes) if source is None else translate_colors(source,scopes,source_styles,to_native=False)
    stock_proof = [xml_compare.canonical(node,readable_scopes) for node in readable]
    original_proof = [xml_compare.canonical(node,old.scopes) for node in (() if old.section is None else old.section)]
    if stock_proof!=original_proof:
        raise ValueError('Source XML conditional rules differ from the original native form')
    replacement = new.section
    compared = rule_comparisons(replacement,new.scopes,strict=True) if replacement is not None else []
    if compared is None:
        return None
    wanted = dict.fromkeys(field for field,_,_ in compared)
    confirmed = binding_paths(block)
    unbound = wanted.keys()-confirmed.keys()
    before_signatures = set() if source is None else set(rule_comparisons(source,scopes))
    recheck = unbound | {field for field,_,_ in set(compared)-before_signatures}
    if recheck:
        attributes = {name:(row,(number,name)) for row,(number,name) in zip(entries,forms.attribute_identities(entries))}
        for field in sorted(recheck):
            parent = attributes.get(field.split('.')[0])
            operands = {kind for name,_,kind in compared if name==field}
            declarations = (new,) if field in compiled_fields else (old,new)
            binding = None if parent is None else local_binding(body,entries,*parent,field,declarations,operands)
            if field in confirmed and (binding is None or list(map(native.render,binding))!=list(map(native.render,confirmed[field]))):
                raise ValueError('Conditional appearance changed a predicate or appearance parameter')
            if binding is None:
                if source is None:
                    return None
                raise ValueError('Conditional appearance requires a native binding for: '+field)
            confirmed[field] = binding
    if replacement is not None:
        target_styles = target_styles or {}
        check_appearance(replacement,readable,readable_scopes,new,target_styles)
        replacement,replacement_scopes = translate_colors(replacement,new.scopes,target_styles,to_native=True)
        if source is not None and [xml_compare.canonical(node,scopes) for node in source]==[
                xml_compare.canonical(node,replacement_scopes) for node in replacement]:
            return raw
    else:
        replacement_scopes = new.scopes
    document = None if source is None else edit_operands(block[-1],root,source,scopes,replacement,replacement_scopes)
    if document is not None:
        payload = BASE64_MARKER+b64encode(document).decode('ascii')+'}'
        return native_collections.splice(raw,raw.decode('utf-8-sig'),[(block[-1].start,block[-1].end,payload)])
    if source is None and not compared:
        return raw
    position = len(root) if source is None else list(root).index(source)
    if source is not None:
        root.remove(source)
    if replacement is not None and len(replacement):
        replacement.tag = STORAGE
        root.insert(position,replacement)
    document = xml_namespaces.render(root,'',dict(scopes)|dict(replacement_scopes)).encode('utf-8-sig')
    bindings = [native.render(node) for path in wanted for node in confirmed[path]]
    payload = BASE64_MARKER+b64encode(document).decode('ascii')+'}'
    substitute = ','.join([str(len(wanted)),*bindings,payload])
    return native_collections.splice(raw,raw.decode('utf-8-sig'),[(block[0].start,block[-1].end,substitute)])


def prepare_layout_change(path, raw, original, target, *, old_module=b'', new_module=b'',
                          source_styles=None, target_styles=None):
    """Keep verified rules and expose only a changed projected layout to the compiler."""
    fields, wanted = compiled_rule_fields(original,target)
    if fields:
        try:
            compiler_base(raw)
        except (ValueError,ET.ParseError):
            return None
        updated = raw
    else:
        updated = edit_rules(raw,original,target,allow_layout_change=True,
                             source_styles=source_styles,target_styles=target_styles)
        if updated is None:
            return None
    before, after = project_xml(original), project_xml(target)
    staged = None if xml_compare.file_equal(path,before,after) else after
    changed = xml_compare.changed_form_sections(path,original,target,forms.SECTION_SLOTS)
    return FormLayoutEdit(path,raw,updated,staged,frozenset(changed),
                          old_module,new_module,(original,target,fields,wanted) if fields else None,
                          source_styles,target_styles)


def first_rules(original, target):
    return APPEARANCE_TOKEN not in original and APPEARANCE_TOKEN in target


def projection_needed(original, target):
    if original==target or not any(APPEARANCE_TOKEN in xml for xml in (original,target)):
        return False
    before, after = detached(original),detached(target)
    if before is None or after is None:
        return False
    old,new = (None if form.section is None else xml_compare.canonical(form.section,form.scopes)
               for form in (before,after))
    return old!=new


def cf_overlay_rejected(compiler, key, raw, target, platform):
    """Distinguish a known rule failure from an ordinary CF overlay result."""
    import ibcmd_backend
    import module_commit

    if not has_verified_rules(raw):
        return False
    with TemporaryDirectory(prefix='cf-form-appearance-',dir=compiler.work) as temporary:
        folder = Path(temporary)
        base, result, layout = folder/'base.cf', folder/'result.cf', folder/'Form.xml'
        ibcmd_backend.write_fragment(base,module_commit.fragment(key,raw,None))
        layout.write_bytes(target)
        try:
            compiler.execute('cf','overlay',base,result,'--platform',platform,'--form-xml',key+'='+str(layout))
        except ibcmd_backend.CompilationRejected as error:
            return is_cf_overlay_rejection(error)
    return False


def is_cf_overlay_rejection(error):
    return 'overlay_failed' in error.codes and OVERLAY_REJECTION in str(error)


@dataclass(frozen=True)
class FormLayoutEdit:
    path: str
    before: bytes
    updated: bytes
    staged: bytes | None
    changed_sections: frozenset[int]
    old_module: bytes
    new_module: bytes
    deferred: tuple[bytes,bytes,frozenset[str],frozenset[str]] | None
    source_styles: dict | None
    target_styles: dict | None

    @property
    def module_path(self):
        return self.path.removesuffix('.xml')+'/Module.bsl'

    def restore(self, compiled, *, updated=None):
        updated = self.updated if updated is None else updated
        if self.staged is None:
            return updated
        projected = compiler_base(self.before)
        if self.deferred is None:
            return compose_layout(projected,compiled,updated,changed_sections=self.changed_sections)
        original,target,fields,wanted = self.deferred
        combined = compose_layout(projected,compiled,updated,changed_sections=self.changed_sections,
                                  retained_paths=wanted,added_fields=fields)
        result = edit_rules(combined,original,target,allow_layout_change=True,compiled_fields=fields,
                            source_styles=self.source_styles,target_styles=self.target_styles)
        if result is None:
            raise ValueError('Compiled layout does not prove the new conditional appearance bindings: '+self.path)
        return result


def plan_cf_edits(compiler, platform, paths, read_original, original, target):
    selected = {key:path for key,path in paths.items()
                if path in original and path in target
                and (APPEARANCE_TOKEN in original[path] or first_rules(original[path],target[path]))
                and not xml_compare.file_equal(path,original[path],target[path])}
    if not selected:
        return {}
    source = read_original(set(selected))
    edits = {}
    styles = {}
    for key,path in selected.items():
        raw = source[key]
        if (not projection_needed(original[path],target[path])
                and not cf_overlay_rejected(compiler,key,raw,target[path],platform)):
            continue
        module = path.removesuffix('.xml')+'/Module.bsl'
        if not styles and (xml_uses_style_colors(original[path]) or xml_uses_style_colors(target[path])):
            styles = dict(source_styles=style_colors(original),target_styles=style_colors(target))
        edit = prepare_layout_change(path,raw,original[path],target[path],
                                     old_module=original.get(module,b''),new_module=target.get(module,b''),**styles)
        if edit is not None:
            edits[key] = edit
    return edits


def finish_cf_edits(compiler, platform, edits, compiled):
    import module_commit

    streams = {}
    for key,edit in edits.items():
        updated = edit.restore(compiled[key] if edit.staged is not None else None)
        if not xml_compare.file_equal(edit.module_path,edit.old_module,edit.new_module):
            updated = module_commit.edit_embedded_form(compiler,key,edit.module_path,
                edit.before,updated,edit.old_module,edit.new_module,platform)
        streams[key] = updated
    return streams


def prepare_complete_edits(compiler, request, paths, before, original, target, source_records, target_records, objects):
    """Prepare complete CF form streams before the remaining XML changes compile."""
    import complete_creation
    import ibcmd_backend

    platform = request['platform']
    edits = plan_cf_edits(compiler,platform,{key:path for key,path in paths.items() if key in before},
                         lambda keys:{key:before[key] for key in keys},original,target)
    projected = {}
    routes = {}
    files = set()
    for key,edit in edits.items():
        files.update((edit.path,edit.module_path))
        if edit.staged is None:
            continue
        projected[edit.path] = edit.staged
        paths_to_compile = (edit.path,)
        if edit.old_module:
            projected[edit.module_path] = edit.old_module
            paths_to_compile += (edit.module_path,)
        routes[key] = dict(owner_id=key.partition('.')[0], paths=paths_to_compile)
    compiled = {}
    if routes:
        with ibcmd_backend.Compiler(request) as scoped:
            compiled,_ = complete_creation.compile_projection(scoped,before,platform,source_records,target_records,
                ChainMap(projected,target),objects,set(),rebound_streams=routes)
    return finish_cf_edits(compiler,platform,edits,compiled), files


def prepare_workspace_edits(compiler, platform, data, frozen, files, bindings, read_original):
    """Project only retained layouts owned by the verified workspace records."""
    from partial_form_files import read_frozen_form_layout, supplied_form_routes

    originals = {}
    paths = {}
    for path in sorted(files.keys() & bindings.keys() & data['files'].keys()):
        key = bindings[path]
        entry = data['entries'].get(key, {})
        owner = entry.get('owner_id')
        definition = data['objects'].get(owner,{}).get('definition')
        if (definition is None or definition['kind'] not in ('Form','CommonForm')
                or path != definition['path'].removesuffix('.xml')+'/Ext/Form.xml'
                or entry.get('status')!='supported' or path not in entry['outputs'] or key!=owner+'.0'
                or data['files'][path]['owner_ids']!=[owner]):
            continue
        route = supplied_form_routes(data,{key:[('--form-xml',path,files[path])]},files)[key]
        original = read_frozen_form_layout(data,frozen,path)
        if APPEARANCE_TOKEN not in original and not first_rules(original,files[path]):
            continue
        paths[key] = path
        originals[path] = original
        if route['module'] in data['files']:
            originals[route['module']] = read_frozen_form_layout(data,frozen,route['module'])
    if any(xml_uses_style_colors(originals[path]) or xml_uses_style_colors(files[path]) for path in paths.values()):
        originals.update(frozen_style_files(data,frozen))
    edits = plan_cf_edits(compiler,platform,paths,read_original,originals,ChainMap(files,originals))
    if not edits:
        return files, edits
    staged = dict(files)
    for edit in edits.values():
        staged[edit.path] = edit.staged if edit.staged is not None else project_xml(files[edit.path])
        if edit.old_module:
            staged[edit.module_path] = edit.old_module
        else:
            staged.pop(edit.module_path,None)
    return staged, edits


def restore_workspace_cf(compiler, platform, candidate, edits):
    """Replace the temporary compiler records with the verified complete form streams."""
    import ibcmd_backend

    if not edits:
        return
    compiled = ibcmd_backend.read_records(candidate,edits)
    records = finish_cf_edits(compiler,platform,edits,compiled)
    restored = candidate.with_suffix('.appearance.cf')
    ibcmd_backend.replace_records(candidate,restored,records,file_backed=True)
    restored.replace(candidate)
