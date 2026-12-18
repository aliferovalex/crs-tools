"""Read typed UUID links in native resources.

Supported layouts include CommandInterface v7, HomePageWorkArea v1,
ExchangePlanContent v1/v2, StandaloneContent v2, Style v1/v2,
AdditionalIndexes v1, accumulation register aggregates and BusinessProcess Flowchart v5.
"""
import uuid,re
from typing import NamedTuple, Optional
from crs_tools.formats import native_metadata as s

# Serialized-value type markers, never metadata dependencies or capabilities.
INDEX_TYPE='4b3b32e1-14f6-4ce8-b4c4-1bc85a74237e'
INDEX_FIELD_TYPE='07c5e7a4-56de-47f1-9895-724a499e8a8c'
# Standard panel definitions that Designer restores on load.
CLIENT_INTERFACE_STANDARD_PANELS=frozenset((
    'b553047f-c9aa-4157-978d-448ecad24248',
    '13322b22-3960-4d68-93a6-fe2dd7f28ca3',
    'c933ac92-92cd-459d-81cc-e0c8a83ced99',
    'cbab57f2-a0f3-4f0a-89ea-4cb19570ab75',
    'b2735bd3-d822-4430-ba59-c9e869693b24',
))
# Platform group identities from ibcmd-rs COMMON_COMMAND_GROUPS.
STANDARD_COMMAND_GROUP_IDS={
    'NavigationPanelOrdinary':'77ea1b8f-dd79-4717-9dba-5628e7f348cf',
    'NavigationPanelSeeAlso':'bc80566a-86a5-4e87-acd4-872239385a2e',
    'NavigationPanelImportant':'1af6d528-0b86-4fba-ab95-bd7475db03ba',
    'ActionsPanelCreate':'4f499c31-050b-47c5-aa84-d0366c0a0da8',
    'ActionsPanelReports':'5b360bff-01a1-49b6-93d2-26e7e8e3a038',
    'ActionsPanelTools':'aabb34e1-98c1-4bd0-bf7f-243f95437b44',
    'FormCommandBarCreateBasedOn':'dc2ade0f-383e-4c78-85f2-c0dabc0e2dc0',
    'FormCommandBarImportant':'cb50f5c0-8013-4262-93a2-f0db379d6b6b',
    'FormNavigationPanelGoTo':'eacad741-96b9-4b3a-bf79-dde9ecead1a1',
    'FormNavigationPanelSeeAlso':'8ab1540c-0bfa-4fa6-a1e1-5d5069efc7d8',
    'FormNavigationPanelImportant':'dc11a6be-de1f-4b64-a7a5-9b17bf4ec9f2',
}
STANDARD_COMMAND_GROUPS=frozenset(STANDARD_COMMAND_GROUP_IDS.values())


class _Reader:
    def __init__(self,raw=None,*,fields=None,reference_atoms=None):
        if fields is None:
            docs=s.Parser(raw.decode('utf-8-sig')).documents()
            if len(docs)!=1 or not isinstance(docs[0],list):raise ValueError('Invalid native resource')
            fields=docs[0]
        self.fields=fields;self.position=0;self.ids=set()
        self.reference_atoms=reference_atoms

    def item(self):
        if self.position>=len(self.fields):raise ValueError('Truncated native resource')
        value=self.fields[self.position];self.position+=1;return value

    def end(self):
        if self.position!=len(self.fields):raise ValueError('Unsupported native resource tail')
        return self.ids

    @staticmethod
    def scalar(value):
        if not isinstance(value,s.Atom) or value.quoted:raise ValueError('Invalid native resource scalar')
        return s.val(value)

    def unsigned(self,value):
        text=self.scalar(value)
        if not text.isascii() or not text.isdecimal():raise ValueError('Invalid native resource unsigned value')
        return text

    def number(self,value,limit=100000):
        text=self.unsigned(value)
        if len(text)>10 or int(text)>limit:raise ValueError('Invalid native resource count/value')
        return int(text)

    def marker(self,value,wanted):
        if self.scalar(value)!=wanted:raise ValueError('Invalid native resource marker')

    def identifier(self,atom,allow_zero=False,*,standard=(),record=True):
        value=str(uuid.UUID(self.scalar(atom)))
        if value==s.ZERO:
            if not allow_zero:raise ValueError('Zero native resource reference')
        elif value not in standard:
            if record:self.ids.add(value)
            if self.reference_atoms is not None:self.reference_atoms.append(atom)
        return value

    def boolean(self,value):
        if not isinstance(value,list) or len(value)!=2 or not isinstance(value[0],s.Atom) or not value[0].quoted or s.val(value[0])!='B':
            raise ValueError('Invalid native resource boolean')
        self.number(value[1],1)

    def visibility(self,value,*,role_atoms=None):
        if not isinstance(value,list) or len(value)!=2:raise ValueError('Invalid visibility wrapper')
        self.marker(value[0],'0');inner=value[1]
        if not isinstance(inner,list) or len(inner)<3:raise ValueError('Invalid visibility payload')
        self.marker(inner[0],'0');self.boolean(inner[1]);count=self.number(inner[2])
        if len(inner)!=3+2*count:raise ValueError('Invalid visibility count')
        roles=set()
        for i in range(3,len(inner),2):
            oid=self.identifier(inner[i])
            roles.add(oid)
            self.boolean(inner[i+1])
            if role_atoms is not None:
                role_atoms.append((oid,inner[i]))
        return roles


def command_interface_slots(raw):
    """Return UUID links by native slot kind and (code, UUID) command selectors."""
    return _command_interface_slots(_Reader(raw))


def command_interface_reference_atoms(docs):
    if len(docs)!=1 or not isinstance(docs[0],list):
        raise ValueError('Invalid native command interface')
    atoms=[]
    _command_interface_slots(_Reader(fields=docs[0],reference_atoms=atoms))
    return atoms


def _command_interface_slots(reader):
    commands=set();links={'Role':set(),'CommandGroup':set(),'Subsystem':set()}
    def group(value,*,allow_zero=False):
        value=reader.identifier(value,allow_zero,standard=STANDARD_COMMAND_GROUPS)
        if value!=s.ZERO and value not in STANDARD_COMMAND_GROUPS:links['CommandGroup'].add(value)
    def subsystem(value,*,allow_zero=False):
        value=reader.identifier(value,allow_zero)
        if value!=s.ZERO:links['Subsystem'].add(value)
    def command(value):
        if not isinstance(value,list):raise ValueError('Invalid command reference')
        if len(value)==1:reader.marker(value[0],'0');return
        if len(value)!=2:raise ValueError('Invalid command reference arity')
        code=reader.number(value[0],2**32-1)
        commands.add((code,reader.identifier(value[1],record=False)))
    reader.marker(reader.item(),'7')
    for section in range(6):
        present=reader.number(reader.item(),1);count=reader.number(reader.item()) if present else 0
        for _ in range(count):
            if section==0:command(reader.item());links['Role'].update(reader.visibility(reader.item()))
            elif section==1:command(reader.item());group(reader.item(),allow_zero=True);reader.number(reader.item(),1)
            elif section==2:group(reader.item(),allow_zero=True);command(reader.item())
            elif section==3:subsystem(reader.item(),allow_zero=True)
            elif section==4:group(reader.item())
            else:subsystem(reader.item());links['Role'].update(reader.visibility(reader.item()))
    reader.end()
    return links,commands


def form_command_interface_slots(raw, *, selector_atoms=None):
    """Read typed command, group and role selectors from each managed form panel."""
    from crs_tools.metadata.forms import native_form_reader

    form=native_form_reader.bundle(raw)
    if len(form)!=10:
        return {}
    panels={}
    for panel, fields in zip(('NavigationPanel','CommandBar'),form[6:8]):
        if isinstance(fields,s.Atom) and not fields.quoted and s.val(fields)=='0':
            continue
        if not isinstance(fields,list):
            raise ValueError('Invalid native form command interface panel')
        reader=_Reader(fields=fields)
        reader.marker(reader.item(),'0')
        # Empty panels may omit the count.
        count=reader.number(reader.item()) if len(fields)>1 else 0
        if len(fields)!=2+count and not (len(fields)==1 and count==0):
            raise ValueError('Invalid native form command interface count')
        commands=set()
        links={'CommandGroup':set(),'Role':set()}
        for _ in range(count):
            row=reader.item()
            if not isinstance(row,list) or len(row)!=9:
                raise ValueError('Invalid native form command interface item')
            reader.marker(row[0],'3')
            command,group=row[2],row[5]
            for selector in (command,group):
                if not isinstance(selector,list) or len(selector) not in (1,2):
                    raise ValueError('Invalid native form interface selector')
                if len(selector)==1:
                    reader.marker(selector[0],'0')
            if len(command)==2:
                code,oid=reader.number(command[0],2**32-1),reader.identifier(command[1])
                commands.add((code,oid))
                if selector_atoms is not None:
                    selector_atoms.append((panel,'Command',code,oid,command[1]))
            if len(group)==2:
                reader.marker(group[0],'0')
                oid=reader.identifier(group[1],allow_zero=True,standard=STANDARD_COMMAND_GROUPS)
                if oid!=s.ZERO and oid not in STANDARD_COMMAND_GROUPS:
                    links['CommandGroup'].add(oid)
                    if selector_atoms is not None:
                        selector_atoms.append((panel,'CommandGroup',None,oid,group[1]))
            role_atoms=[] if selector_atoms is not None else None
            links['Role'].update(reader.visibility(row[8],role_atoms=role_atoms))
            if selector_atoms is not None:
                selector_atoms.extend((panel,'Role',None,oid,atom) for oid,atom in role_atoms)
        reader.end()
        panels[panel]=links,commands
    return panels


def command_interface_selectors(raw):
    """Return other metadata links and the (code, UUID) command selectors."""
    links,commands=command_interface_slots(raw)
    return set().union(*links.values()),commands


def command_interface_references(raw):
    """Return other metadata links and links in command slots separately."""
    links,commands=command_interface_selectors(raw)
    return links,{value for _,value in commands}


def command_interface(raw):
    links,commands=command_interface_references(raw)
    return links|commands


def _home_page(raw):
    reader=_Reader(raw);reader.marker(reader.item(),'1');template=reader.number(reader.item(),2);forms=set();columns=[]
    for column in range(2):
        rows=[]
        count=reader.number(reader.item())
        if template==0 and column==1 and count:raise ValueError('One-column home page has right-column items')
        for _ in range(count):
            item=reader.item()
            if not isinstance(item,list) or len(item)!=4:raise ValueError('Invalid home page item')
            reader.marker(item[0],'0');form=item[1]
            if not isinstance(form,list) or len(form)!=2:raise ValueError('Invalid home page form')
            reader.marker(form[0],'0')
            identity=reader.identifier(form[1])
            forms.add(identity)
            reader.unsigned(item[2])
            rows.append((identity,reader.visibility(item[3])))
        columns.append(rows)
    has_display=reader.position<len(reader.fields)
    if has_display:reader.number(reader.item(),2)
    identities=reader.end()
    # ibcmd-rs writes 2 when legacy XML has no MACommandInterfaceDisplays.
    fields=reader.fields if has_display else [*reader.fields,s.atom(2)]
    return identities,fields,forms,columns


def home_page(raw):
    return _home_page(raw)[0]


def home_page_values(raw):
    """Keep the full layout, treating the absent legacy display slot as default."""
    return _home_page(raw)[1]


def home_page_forms(raw):
    """Return form UUIDs, excluding roles used by the same layout."""
    return _home_page(raw)[2]


def home_page_rows(raw):
    """Return the ordered form UUID and its visibility roles in each column."""
    return _home_page(raw)[3]


def exchange_plan(raw):
    return {oid for oid,_ in _exchange_plan_records(raw)}


def exchange_plan_modes(raw):
    rows=_exchange_plan_records(raw)
    modes=dict(rows)
    if len(modes)!=len(rows):raise ValueError('Duplicate native exchange plan participant')
    return modes


def _exchange_plan_records(raw):
    reader=_Reader(raw);version=reader.scalar(reader.item())
    if version not in ('1','2'):raise ValueError('Unsupported exchange plan content version')
    count=reader.number(reader.item())
    # Designer 8.5.1 accepts Deny=0 / Allow=1. ibcmd's Auto=2 round-trips
    # through its own exporter but fails the independent platform XML contract.
    rows=[]
    for _ in range(count):
        oid=reader.identifier(reader.item())
        rows.append((oid,reader.number(reader.item(),1)))
    if version=='2':reader.marker(reader.item(),'0')
    reader.end()
    return rows


class StandaloneLayout(NamedTuple):
    references: set
    fields: list
    priority_index: Optional[int]
    settings_index: Optional[int]


def standalone_layout(raw):
    """Read both v2 layouts, keeping the two native positions needed for proof."""
    reader=_Reader(raw);reader.marker(reader.item(),'2')
    for _ in range(reader.number(reader.item())):reader.identifier(reader.item())
    if reader.position==len(reader.fields):return StandaloneLayout(reader.end(),reader.fields,None,None)
    for _ in range(reader.number(reader.item())):reader.identifier(reader.item())
    priority_index=reader.position
    for _ in range(reader.number(reader.item())):
        reader.identifier(reader.item());reader.marker(reader.item(),'2')
    settings_index=reader.position
    # Designer exposes this separate field as DataExchangeSettings.ExchangePlanUUID.
    reader.identifier(reader.item(),allow_zero=True)
    reader.number(reader.item(),1)
    for _ in range(4):reader.unsigned(reader.item())
    return StandaloneLayout(reader.end(),reader.fields,priority_index,settings_index)


def standalone_content(raw):
    return standalone_layout(raw).references


def style(raw):
    """Read typed StyleItem keys and references in Style revisions 1 and 2."""
    reader=_Reader(raw);revision=reader.number(reader.item(),2)
    if revision not in (1,2):raise ValueError('Unsupported native style revision')
    def fields(value,length):
        if not isinstance(value,list) or len(value)!=length:raise ValueError('Invalid native style tuple')
        return value
    def integer(value):
        text=reader.scalar(value)
        if not re.fullmatch(r'-?(?:0|[1-9][0-9]{0,18})',text) or text=='-0':raise ValueError('Invalid native style integer')
        return int(text)
    def reference(value):
        if not isinstance(value,list):raise ValueError('Invalid native style reference')
        if len(value)==1:
            if not -2147483648<=integer(value[0])<0:raise ValueError('Invalid native standard style reference')
        else:
            fields(value,2);reader.marker(value[0],'0');reader.identifier(value[1])
    def color(value):
        fields(value,4 if revision==2 else 3);reader.marker(value[0],'4' if revision==2 else '3')
        variant=reader.number(value[1],3)
        if revision==2:reader.marker(value[3],str(variant))
        if variant==3:reference(value[2])
        else:
            fields(value[2],1);integer(value[2][0])
    def font(value):
        if not isinstance(value,list) or len(value)<6:raise ValueError('Invalid native style font')
        reader.marker(value[0],'8' if revision==2 else '7');reader.marker(value[1],'2')
        mask=reader.number(value[2],62)
        if mask&1:raise ValueError('Unsupported native style font mask')
        fields(value,6+sum(bool(mask&bit) for bit in (2,4,8,16,32)));reference(value[3])
        for member in value[4:-2]:integer(member)
        reader.marker(value[-2],'1');integer(value[-1])
    def border(value):
        fields(value,6);reader.marker(value[0],'3');reader.marker(value[1],'1');reference(value[2])
        for member in value[3:]:integer(member)
    for _ in range(reader.number(reader.item())):
        item=fields(reader.item(),3);reference(item[0]);kind=reader.number(item[1],2)
        (color,font,border)[kind](item[2])
    if revision==2:
        trailer=reader.item()
        if isinstance(trailer,list) and len(trailer)==1:reader.marker(trailer[0],'0')
        else:
            fields(trailer,2);reader.marker(trailer[0],'1');entry=fields(trailer[1],2)
            reader.marker(entry[0],'0');color(entry[1])
    return reader.end()


class AdditionalIndex(NamedTuple):
    identity: str
    name: str
    table: str
    indexed_fields: tuple
    additional_fields: tuple


def additional_index_rows(raw):
    """Read ordered indexes and field selectors in the native v1 format."""
    return _additional_index_rows(_Reader(raw))


def project_additional_index_selectors(raw, codes):
    """Replace compiler placeholders at verified field positions only."""
    reader = _Reader(raw)
    remaining = set(codes)

    def project(slot, identity):
        if identity in codes:
            slot[:] = [s.atom(codes[identity])]
            remaining.discard(identity)

    _additional_index_rows(reader, project=project)
    if remaining:
        raise ValueError('Missing projected additional index field: ' + min(remaining))
    return s.text_bytes([reader.fields])


def _additional_index_rows(reader, *, project=None):
    reader.marker(reader.item(),'1');entries=reader.item();seen=set()
    def fields(value,length):
        if not isinstance(value,list) or len(value)!=length:raise ValueError('Invalid native additional-index tuple')
        return value
    def typed(value,kind):
        fields(value,3)
        if not isinstance(value[0],s.Atom) or not value[0].quoted or s.val(value[0])!='#':raise ValueError('Invalid native additional-index type marker')
        reader.marker(value[1],kind);return value[2]
    def selector(value):
        fields(value,2);reader.marker(value[0],'0');return reader.identifier(value[1],record=False)
    def field_list(value):
        if not isinstance(value,list) or not value:raise ValueError('Invalid native index field list')
        fields(value,1+reader.number(value[0]))
        selectors=[]
        for entry in value[1:]:
            payload=fields(typed(entry,INDEX_FIELD_TYPE),2);reader.marker(payload[0],'1');slot=payload[1]
            if isinstance(slot,list) and len(slot)==1:
                code=reader.scalar(slot[0])
                if not re.fullmatch(r'-[1-9][0-9]{0,9}',code) or int(code)<-2147483648:raise ValueError('Invalid native standard index field')
                selectors.append(int(code))
            else:
                identity=selector(slot)
                selectors.append(identity)
                if project is not None:
                    project(slot, identity)
        return tuple(selectors)
    if not isinstance(entries,list) or not entries:raise ValueError('Invalid native index list')
    fields(entries,1+reader.number(entries[0]))
    result=[]
    for entry in entries[1:]:
        payload=fields(typed(entry,INDEX_TYPE),8);reader.marker(payload[0],'1')
        identity=str(uuid.UUID(reader.scalar(payload[1])))
        if identity==s.ZERO or identity in seen:raise ValueError('Invalid or duplicate local index ID')
        seen.add(identity)
        indexed=field_list(payload[2]);additional=field_list(payload[3])
        if not isinstance(payload[4],s.Atom) or not payload[4].quoted:raise ValueError('Invalid native index name')
        table=selector(payload[5]);reader.marker(payload[6],'1');reader.marker(payload[7],s.ZERO)
        result.append(AdditionalIndex(identity,s.val(payload[4]),table,indexed,additional))
    reader.end()
    return result


def additional_indexes(raw,*,standard_fields=None,index_ids=None):
    """Only table/field selectors are metadata links; index IDs are local."""
    references=set()
    for row in additional_index_rows(raw):
        if index_ids is not None:index_ids.add(row.identity)
        references.add(row.table)
        for field in row.indexed_fields+row.additional_fields:
            if isinstance(field,str):references.add(field)
            elif standard_fields is not None:standard_fields.add(field)
    return references


def aggregates(raw, *, aggregate_ids=None):
    """Read dimension links from a register's aggregate table."""
    from crs_tools.metadata.metadata_identifiers import value_type_id

    reader = _Reader(raw)
    identity_type = value_type_id('PredefinedIdentity')

    def fields(value, size):
        if not isinstance(value, list) or len(value) != size:
            raise ValueError('Invalid native aggregate table layout')
        return value

    def string(value):
        if not isinstance(value, s.Atom) or not value.quoted:
            raise ValueError('Invalid native aggregate table string')
        return s.val(value)

    def identity(value):
        ref, type_id, payload = fields(value, 3)
        if string(ref) != '#':
            raise ValueError('Invalid native aggregate identity marker')
        reader.marker(type_id, identity_type)
        flag, identifier = fields(payload, 2)
        reader.marker(flag, '1')
        value = str(uuid.UUID(reader.scalar(identifier)))
        if value == s.ZERO:
            raise ValueError('Zero native aggregate identity')
        return value

    reader.marker(reader.item(), '0')
    version, definitions, data, tail = fields(reader.item(), 4)
    reader.marker(version, '9')
    if s.render(tail) != '{0,0}' or not isinstance(definitions, list) or len(definitions) < 4:
        raise ValueError('Invalid native aggregate table header')
    count = reader.number(definitions[0])
    fields(definitions, 1 + count)
    column_ids = set()
    dimensions = set()
    for pos, column in enumerate(definitions[1:]):
        column_id, name, spec, label, flag = fields(column, 5)
        column_id = reader.number(column_id)
        if column_id in column_ids:
            raise ValueError('Duplicate native aggregate column')
        column_ids.add(column_id)
        string(label)
        reader.marker(flag, '0')
        marker, pattern = fields(spec, 2)
        if string(marker) != 'Pattern':
            raise ValueError('Invalid native aggregate column pattern')
        if pos < 3:
            expected = '{"#",'+identity_type+'}' if pos == 0 else '{"N"}'
            if string(name) or s.render(pattern) != expected:
                raise ValueError('Invalid native aggregate value column')
        else:
            if s.render(pattern) != '{"B"}':
                raise ValueError('Invalid native aggregate dimension column')
            value, = fields(s.Parser(string(name)).documents(), 1)
            dimension = identity(value)
            if dimension in dimensions:
                raise ValueError('Duplicate native aggregate dimension')
            dimensions.add(dimension)

    marker, width, *cells = fields(data, 5 + 2 * count)
    reader.marker(marker, '2')
    if reader.number(width) != count:
        raise ValueError('Invalid native aggregate row width')
    offsets = {reader.number(value) for value in cells[0:-3:2]}
    mapped = {reader.number(value) for value in cells[1:-3:2]}
    if len(offsets) != count or mapped != column_ids:
        raise ValueError('Invalid native aggregate column mapping')
    rows, column_tail, row_tail = cells[-3:]
    for value in (column_tail, row_tail):
        if not re.fullmatch(r'-1|[0-9]{1,10}', reader.scalar(value)):
            raise ValueError('Invalid native aggregate table counter')
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError('Invalid native aggregate row list')
    reader.marker(rows[0], '1')
    fields(rows, 2 + reader.number(rows[1]))
    identities = set()
    positions = set()
    for row in rows[2:]:
        marker, position, width, aggregate, usage, period, *flags, tail = fields(row, 4 + count)
        reader.marker(marker, '2')
        position = reader.number(position)
        value = identity(aggregate)
        if position in positions or value in identities or reader.number(width) != count:
            raise ValueError('Invalid or duplicate native aggregate row')
        positions.add(position)
        identities.add(value)
        for cell, limit in ((usage, 1), (period, 6)):
            code, number = fields(cell, 2)
            if string(code) != 'N':
                raise ValueError('Invalid native aggregate setting')
            reader.number(number, limit)
        for flag in flags:
            reader.boolean(flag)
        reader.marker(tail, '0')
    if aggregate_ids is not None:
        aggregate_ids.update(identities)
    # An empty table may retain columns for dimensions already removed from the register.
    if identities:
        reader.ids.update(dimensions)
    return reader.end()


def empty_aggregates(raw):
    identities = set()
    aggregates(raw, aggregate_ids=identities)
    return not identities


def validate_client_application_interface(raw):
    """Check the five panel definitions supplied by the platform."""
    reader = _Reader(raw)
    reader.marker(reader.item(), '1')
    for code in range(1, 5):
        area = reader.item()
        if not isinstance(area, list) or len(area) != 3 or not isinstance(area[2], list):
            raise ValueError('Invalid native client interface area')
        reader.marker(area[0], '0')
        reader.marker(area[1], str(code))
    panels = set()
    standard = set()
    while (code := reader.number(reader.item(), 2)):
        panel = reader.item()
        if not isinstance(panel, list) or len(panel) not in (2, 3):
            raise ValueError('Invalid native client interface panel definition')
        identifier = str(uuid.UUID(reader.scalar(panel[0])))
        if identifier == s.ZERO or identifier in panels:
            raise ValueError('Invalid or duplicate native client interface panel definition')
        panels.add(identifier)
        if code == 2:
            standard.add(identifier)
    reader.end()
    if standard != CLIENT_INTERFACE_STANDARD_PANELS:
        raise ValueError('Client application interface requires the complete standard panel definitions')


def _flowchart_style_value(reader,value,*,font=False):
    """Read a custom style UUID from a colour or font slot in a route map."""
    if not isinstance(value,list) or len(value)<3:return
    revision=reader.scalar(value[0]);variant=reader.scalar(value[1])
    if font:
        if revision not in ('7','8') or variant!='2' or len(value)<6:return
        payload=value[3]
    else:
        if variant!='3' or (revision,len(value)) not in (('3',3),('4',4)):return
        if revision=='4':reader.marker(value[3],variant)
        payload=value[2]
    if isinstance(payload,list) and len(payload)==2:
        reader.marker(payload[0],'0')
        reader.identifier(payload[1])


def picture_field_uuid(field):
    """Read the UUID token from a verified native picture address."""
    try:
        token=field[2][1]
        oid=s.val(token)
        flag=s.val(field[6])
        if (oid==s.ZERO or str(uuid.UUID(oid))!=oid or flag not in ('0','1')
                or s.render(field)!=f'{{4,1,{{0,{oid}}},"",-1,-1,{flag},0,""}}'):
            return None
    except (ValueError,TypeError,IndexError):
        return None
    return oid,token


def flowchart_picture_field(code, row):
    """Return a picture field from a verified Decoration or Activity."""
    def scalar(node):
        return node.value if isinstance(node,s.Atom) and not node.quoted else None

    if not isinstance(row,list) or len(row) not in (3,8):
        return None
    revision=scalar(row[1])
    wrapper=row[2]
    if not isinstance(wrapper,list) or len(wrapper)!=1 or not isinstance(wrapper[0],list):
        return None
    inner=wrapper[0]
    if code==0 and (len(row),revision,len(inner))==(3,'2',12) and scalar(inner[1])=='6':
        return inner[7]
    if code!=5 or (len(row),revision,len(inner))!=(8,'8',4) or not isinstance(inner[0],list):
        return None
    geometry=inner[0]
    if (len(geometry)<10 or scalar(geometry[1])!='5' or scalar(geometry[6])!=str((len(geometry)-10)//2)
            or len(geometry)%2):
        return None
    return geometry[-2]


def _flowchart_item_references(reader,code,record,picture_ids):
    if not isinstance(record,list):return
    geometry_index=6 if code==1 else 2
    if geometry_index>=len(record):return
    wrapper=record[geometry_index]
    if not isinstance(wrapper,list) or len(wrapper)!=1 or not isinstance(wrapper[0],list) or not wrapper[0]:
        return
    inner=wrapper[0]
    geometry=inner if code in (0,1) else inner[0]
    if not isinstance(geometry,list) or not geometry:return
    style=geometry[0]
    if not isinstance(style,list) or len(style)!=14 or reader.scalar(style[0])!='7':return
    for color in style[1:4]:_flowchart_style_value(reader,color)
    _flowchart_style_value(reader,style[4],font=True)
    if picture_ids:
        reference=picture_field_uuid(flowchart_picture_field(code,record))
        if reference is not None and reference[0] in picture_ids:
            reader.identifier(reference[1])
    if code==6:
        if len(inner)<3:raise ValueError('Missing native switch style cases')
        reader.marker(inner[1],'2')
        cases=reader.number(inner[2])
        if len(inner)!=3+2*cases:raise ValueError('Invalid native switch style cases')
        for color in inner[4::2]:_flowchart_style_value(reader,color)


def flowchart_links(raw, *, allow_addressing=True, picture_ids=()):
    """Read style, activity and subprocess links in a native graphical scheme."""
    from crs_tools.metadata.metadata_identifiers import value_type_id

    reader = _Reader(raw)
    design_time_ref = value_type_id('DesignTimeRef')
    reader.marker(reader.item(), '5')
    settings=reader.item()
    if not isinstance(settings,list):
        raise ValueError('Invalid native flowchart settings')
    if len(settings)==1 and isinstance(settings[0],list) and len(settings[0])>=2 and reader.scalar(settings[0][0])=='1':
        _flowchart_style_value(reader,settings[0][1])
    count = reader.number(reader.item())
    pairs = set()

    def fields(value, size):
        if not isinstance(value, list) or len(value) != size:
            raise ValueError('Invalid native flowchart link record')
        return value

    for _ in range(count):
        code = reader.number(reader.item(), limit=10)
        record = reader.item()
        _flowchart_item_references(reader,code,record,picture_ids)
        if code == 10:
            reader.identifier(fields(record, 6)[4], allow_zero=True)
        elif code == 5:
            addressing = fields(record, 8)[6]
            if not isinstance(addressing, list) or not addressing or reader.number(addressing[0]) != len(addressing) - 1:
                raise ValueError('Invalid native flowchart addressing attributes')
            if not allow_addressing and len(addressing) > 1:
                raise ValueError('Graphical template addressing is lost on platform export')
            for row in addressing[1:]:
                attribute, value = fields(row, 2)
                reader.identifier(attribute)
                if s.render(value) == '{"U"}':
                    continue
                marker, value_type, payload = fields(value, 3)
                if not isinstance(marker, s.Atom) or not marker.quoted or s.val(marker) != '#':
                    raise ValueError('Invalid native flowchart addressing value')
                reader.marker(value_type, design_time_ref)
                flag, type_id, instance_id = fields(payload, 3)
                reader.marker(flag, '0')
                reader.identifier(type_id, allow_zero=True)
                pairs.add((str(uuid.UUID(reader.scalar(type_id))), str(uuid.UUID(reader.scalar(instance_id)))))
        elif not isinstance(record, list):
            raise ValueError('Invalid native flowchart item')
    if reader.number(reader.item()) < count:
        raise ValueError('Invalid native flowchart item counter')
    return reader.end(), pairs


def flowchart(raw):
    return flowchart_links(raw)[0]


def graphical_template_links(raw, *, allow_addressing=True, picture_ids=()):
    """Graphical templates may carry native tuples or a serialized XML document."""
    text = raw[3:] if raw.startswith(b'\xef\xbb\xbf') else raw
    if text.lstrip().startswith(b'<'):
        from xml.etree import ElementTree as ET

        if b'<!DOCTYPE' in text.upper() or b'<!ENTITY' in text.upper():
            raise ValueError('Unsafe graphical template XML')
        try:
            root = ET.fromstring(text)
        except ET.ParseError as error:
            raise ValueError('Invalid native graphical template XML') from error
        scheme = '{http://v8.1c.ru/8.3/xcf/scheme}'
        if root.tag != scheme + 'GraphicalSchema':
            raise ValueError('Unexpected native graphical template XML')
        if not allow_addressing and any(len(row) for row in root.iter(scheme + 'AddressingAttributes')):
            raise ValueError('Graphical template addressing is lost on platform export')
        # This representation stores readable names without native tuple links.
        return set(), set()
    return flowchart_links(raw,allow_addressing=allow_addressing,picture_ids=picture_ids)


READERS={'command-interface':command_interface,'home-page':home_page,
         'exchange-plan-content':exchange_plan,'standalone-content':standalone_content,'style':style,
         'additional-indexes':additional_indexes,'aggregates':aggregates,'flowchart':flowchart}


def references(role,raw):
    if role not in READERS:raise ValueError('Unsupported native resource reference role: '+str(role))
    return READERS[role](raw)


def unaffected_references(role,raw,known,affected):
    """Return the complete known reference set when every identity survives."""
    try:links=references(role,raw)
    except (ValueError,IndexError,UnicodeError):return None
    return links if links<=known and not links&affected else None
