"""Read predefined names/UUIDs from native CF rowsets; never write properties."""
import re
import uuid
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import metadata_identifiers as ids, native_identity

# Native asset routes and rowset families evidenced by ibcmd-rs source_assets.
FAMILIES = {
    'Catalog': ('0', '.1c'),
    'ChartOfCharacteristicTypes': ('1', '.7'),
    'ChartOfAccounts': ('2', '.9'),
    'ChartOfCalculationTypes': ('9', '.2'),
}
CALCULATION_TABLES = ((6, 'Displaced', 1), (7, 'Base', 2), (8, 'Leading', 2))


def number(node):
    value = s.val(node)
    if not value.isdecimal() or str(int(value)) != value:
        raise ValueError('Invalid predefined rowset count')
    return int(value)


def typed_uuid(node):
    if (not isinstance(node, list) or len(node) != 3 or s.val(node[0]) != '#'
            or s.val(node[1]) != ids.value_type_id('PredefinedIdentity')
            or not isinstance(node[2], list) or len(node[2]) != 2 or s.val(node[2][0]) != '1'):
        raise ValueError('Invalid predefined identity value')
    return str(uuid.UUID(s.val(node[2][1])))


def read(raw, kind):
    try:
        return _read(raw, kind)
    except (IndexError, TypeError, AttributeError, UnicodeError) as error:
        raise ValueError('Invalid native predefined stream: ' + type(error).__name__) from None


def account_dimension_cells(raw):
    """Return each account's parent, identity, name and native subkonto cell."""
    cells = []
    try:
        _read(raw, 'ChartOfAccounts', account_cells=cells)
    except (IndexError, TypeError, AttributeError, UnicodeError) as error:
        raise ValueError('Invalid native predefined account row: ' + type(error).__name__) from None
    return cells


def account_dimension_values(raw):
    """Read ordered subkonto UUIDs and turnover flags for each account."""
    reference='{"Pattern",{"#",'+ids.value_type_id('PredefinedIdentity')+'}}'
    boolean='{"Pattern",{"B"}}'
    table=ids.value_type_id('PredefinedCalculationTable')
    values={}
    try:
        for parent,oid,name,cell in account_dimension_cells(raw):
            if s.render(cell)=='{"U"}':
                values[parent,oid,name]=()
                continue
            if (len(cell)!=3 or s.val(cell[0])!='#' or s.val(cell[1])!=table or not isinstance(cell[2],list)
                    or len(cell[2]) not in (3,4) or s.val(cell[2][0])!='9'
                    or len(cell[2])==4 and s.render(cell[2][3])!='{0,0}'):
                raise ValueError('Invalid native subkonto table')
            schema,rows=cell[2][1:3]
            count=number(schema[0])
            if (count<2 or len(schema)!=count+1 or len(rows) not in (3+2*count,5+2*count)
                    or [s.val(row) for row in rows[:2]]!=['2',str(count)]):
                raise ValueError('Invalid native subkonto table schema')
            columns={number(row[0]):(s.val(row[1]),s.render(row[2])) for row in schema[1:] if len(row)==5}
            offsets={number(rows[i+1]):number(rows[i]) for i in range(2,2+2*count,2)}
            if (set(columns)!=set(range(count)) or set(offsets)!=columns.keys() or set(offsets.values())!=columns.keys()
                    or columns[0]!=('',reference) or columns[1]!=('',boolean)):
                raise ValueError('Invalid native subkonto column mapping')
            flags=set()
            for position in range(2,count):
                flag,pattern=columns[position]
                if flag==s.ZERO or str(uuid.UUID(flag))!=flag or flag in flags or pattern!=boolean:
                    raise ValueError('Invalid native subkonto accounting flag column')
                flags.add(flag)
            items=rows[2+2*count]
            if not isinstance(items,list) or len(items)<2 or s.val(items[0])!='1' or number(items[1])!=len(items)-2:
                raise ValueError('Invalid native subkonto row count')
            refs=[]
            for row in items[2:]:
                if len(row)!=4+count or s.val(row[0])!='2' or number(row[2])!=count or s.val(row[-1])!='0':
                    raise ValueError('Invalid native subkonto row')
                identity=typed_uuid(row[3+offsets[0]])
                fields=[s.render(row[3+offsets[column]]) for column in range(1,count)]
                if identity==s.ZERO or any(flag not in ('{"B",0}','{"B",1}') for flag in fields):
                    raise ValueError('Invalid native subkonto identity or turnover flag')
                refs.append((identity,fields[0]=='{"B",1}'))
            values[parent,oid,name]=tuple(refs)
    except (IndexError,TypeError,AttributeError,UnicodeError) as error:
        raise ValueError('Invalid native subkonto table: '+type(error).__name__) from None
    return values


def account_dimension_configuration(body, oid, platform):
    """Return the chart name, subkonto limit and declared characteristic-types reference."""
    name, limit, owner = account_dimension_fields(body, oid, platform)
    return name, number(limit), owner


def account_dimension_fields(body, oid, platform):
    """Locate the checked limit and provider tokens in the native chart body."""
    from crs_tools.metadata import native_inline
    from crs_tools.metadata import native_object_profiles

    document, = s.Parser(body.decode('utf-8-sig')).documents()
    common = native_identity.common_identity([document], oid)
    layout = native_object_profiles.layout('ChartOfAccounts', platform)
    limit = native_inline.at(document, layout['scalar_properties']['MaxExtDimensionCount']['path'])
    owner = native_inline.at(document, layout['reference_values']['ExtDimensionTypes']['path'])
    if not isinstance(limit, s.Atom) or not isinstance(owner, s.Atom) or limit.quoted or owner.quoted:
        raise ValueError('Invalid native chart subkonto declaration')
    if s.val(owner) != s.ZERO:
        native_identity.identifier(s.val(owner))
    return s.val(common[2]), limit, owner


def account_dimension_owner(body, oid, platform):
    _, limit, owner = account_dimension_configuration(body, oid, platform)
    return str(uuid.UUID(s.val(owner))) if limit and s.val(owner) != s.ZERO else None


TYPE_DESCRIPTION = 'f5c65050-3bbb-11d5-b988-0050bae0a95d'


def characteristic_items(raw):
    """Read the ordered tree including non-identity fields of supported .7 rows."""
    rows = []
    try:
        _read(raw, 'ChartOfCharacteristicTypes', characteristic=rows)
    except (IndexError, TypeError, AttributeError, UnicodeError):
        raise ValueError('Invalid native characteristic items') from None
    return rows


def _characteristic_schema(schema):
    arms = ('"#",'+ids.value_type_id('PredefinedIdentity'), '"B"', '"S"', '"S"',
            '"S",150,1', '"#",'+TYPE_DESCRIPTION, '"N"')
    return len(schema) == 8 and all(
        s.render(column) == '{'+str(i)+',"",{"Pattern",{'+arm+'}},"",0}'
        for i,(column,arm) in enumerate(zip(schema[1:],arms), 1))


def _characteristic_row(parent, identifier, cells):
    _, flag, name, code, description, typed, reserved = cells
    if (s.render(flag) not in ('{"B",0}', '{"B",1}') or s.render(reserved) != '{"N",0}'
            or any(len(c) != 2 or s.render(c[0]) != '"S"' or not c[1].quoted
                   for c in (name,code,description))
            or len(typed) != 3 or s.render(typed[0]) != '"#"' or s.render(typed[1]) != TYPE_DESCRIPTION
            or not isinstance(typed[2],list) or s.render(typed[2][0]) != '"Pattern"'):
        raise ValueError('Invalid characteristic item properties')
    if identifier == s.ZERO and (s.val(flag[1]) != '1' or len(typed[2]) != 1
                                 or s.val(code[1]) or s.val(description[1])):
        raise ValueError('Invalid characteristic synthetic root')
    return parent, identifier, s.val(flag[1]) == '1', s.val(name[1]), s.val(code[1]), s.val(description[1]), typed[2]


def _read(raw, kind, calculation_links=None, calculation_owner=None, *, account_cells=None, calculation_rows=None,
          compiled_calculation=False, characteristic=None):
    if kind not in FAMILIES:raise ValueError('Unsupported predefined owner family: '+str(kind))
    marker, _ = FAMILIES[kind]
    docs = s.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs) != 1 or not isinstance(docs[0], list) or s.val(docs[0][0]) != marker:
        raise ValueError('Predefined stream family differs from its owner')
    root = docs[0]
    if kind == 'ChartOfCalculationTypes':
        if len(root) not in (3, 4) or len(root) == 4 and s.render(root[3]) != '{0,0}':
            raise ValueError('Invalid predefined root rowset')
        schema, rows = root[1:3]
    else:
        if len(root) != 2 or not isinstance(root[1], list) or len(root[1]) not in (3, 5) or s.val(root[1][0]) != '1':
            raise ValueError('Invalid predefined nested rowset')
        schema, rows = root[1][1:3]
    count = number(schema[0])
    if count <= 0 or len(schema) != count + 1:
        raise ValueError('Invalid predefined schema count')
    columns = [number(row[0]) for row in schema[1:]]
    if len(set(columns)) != count or len(rows) not in (3 + 2 * count, 5 + 2 * count) or s.val(rows[0]) != '2' or number(rows[1]) != count:
        raise ValueError('Invalid predefined rowset schema')
    tail = rows[-2:] if len(rows) == 5 + 2 * count else root[1][-2:] if kind != 'ChartOfCalculationTypes' and len(root[1]) == 5 else None
    offsets = {number(rows[pos + 1]): number(rows[pos]) for pos in range(2, 2 + 2 * count, 2)}
    if set(offsets) != set(columns) or set(offsets.values()) != set(range(count)):
        raise ValueError('Invalid predefined column mapping')
    if characteristic is not None and not _characteristic_schema(schema):
        raise ValueError('Unsupported characteristic item schema')
    names = {}; identifiers = set(); indexes = set()

    def item_list(node):
        if not isinstance(node, list) or len(node) < 2 or s.val(node[0]) != '1' or number(node[1]) != len(node) - 2:
            raise ValueError('Invalid predefined child count')
        return node[2:]

    def visit(node, synthetic=False, parent=s.ZERO):
        if not isinstance(node, list) or len(node) < 4 or s.val(node[0]) != '2':
            raise ValueError('Invalid predefined item row')
        index = number(node[1]); size = number(node[2]); end = 3 + size
        if index in indexes or size > count or len(node) not in (end + 1, end + 2):
            raise ValueError('Invalid predefined row length/index')
        indexes.add(index)
        values = node[3:end]
        id_column = 1 if kind in ('ChartOfCharacteristicTypes', 'ChartOfCalculationTypes') else 0
        if offsets.get(id_column, count) >= size:raise ValueError('Missing predefined identity column')
        identifier = typed_uuid(values[offsets[id_column]])
        if kind == 'ChartOfAccounts':name_offset = offsets.get(1, count)
        elif kind == 'ChartOfCharacteristicTypes':name_offset = offsets.get(3, count)
        elif kind == 'ChartOfCalculationTypes':name_offset = offsets.get(2, count)
        else:
            # Generic/characteristic rows optionally store a reserved parent ref.
            third = values[offsets[2]] if offsets.get(2, count) < size else None
            name_column = 3 if isinstance(third, list) and third and s.val(third[0]) == '#' else 2
            name_offset = offsets.get(name_column, count)
        if name_offset >= size:raise ValueError('Missing predefined name column')
        name = values[name_offset]
        if not isinstance(name, list) or len(name) != 2 or s.val(name[0]) != 'S' or not name[1].quoted:
            raise ValueError('Invalid predefined name value')
        name = s.val(name[1])
        if synthetic:
            if identifier != s.ZERO:raise ValueError('Predefined synthetic root has a nonzero identity')
        else:
            if (identifier == s.ZERO or identifier in identifiers or name.casefold() in names
                    or not re.fullmatch(r'[^\W\d]\w{0,79}', name, re.UNICODE)):
                raise ValueError('Duplicate or invalid predefined item identity/name')
            identifiers.add(identifier);names[name.casefold()] = (name, identifier)
        if characteristic is not None:
            if size != count:
                raise ValueError('Incomplete characteristic row')
            item = _characteristic_row(parent, identifier, [values[offsets[i]] for i in range(1,8)])
            if not synthetic:
                characteristic.append(item)
        if account_cells is not None:
            offset = offsets.get(6, count)
            if offset >= size or not isinstance(values[offset], list):
                raise ValueError('Missing native predefined account subkonto value')
            account_cells.append((parent, identifier, name, values[offset]))
        if kind=='ChartOfCalculationTypes':
            tables = {}
            for column,section,width in CALCULATION_TABLES:
                offset=offsets.get(column,count)
                if offset<size:
                    links=_calculation_table(values[offset],width,compiled=compiled_calculation)
                    if calculation_rows is not None:
                        pairs=links if width==2 else tuple((calculation_owner,target) for (target,) in links)
                        tables[section]=(values[offset],pairs)
                    if calculation_links is not None:
                        if width==2:calculation_links.update(links)
                        elif calculation_owner is not None:
                            calculation_links.update((calculation_owner,target) for (target,) in links)
            if calculation_rows is not None:
                calculation_rows.append((identifier,name,tables))
        flag = s.val(node[end])
        if flag == '0' and len(node) == end + 1:return
        if flag != '1' or len(node) != end + 2:raise ValueError('Invalid predefined children flag')
        for child in item_list(node[end + 1]):visit(child, parent=identifier)

    roots = item_list(rows[2 + 2 * count])
    if tail is not None:
        empty_calculation = (kind == 'ChartOfCalculationTypes' and not roots
                             and all(isinstance(value, s.Atom) and not value.quoted for value in tail)
                             and (s.val(tail[0]), s.val(tail[1])) == (str(count - 1), '-1'))
        if not empty_calculation:
            if s.val(tail[0]) != '-1':
                raise ValueError('Invalid predefined rowset tail')
            number(tail[1])
    if kind == 'ChartOfCalculationTypes':
        for row in roots:visit(row)
    else:
        if len(roots) != 1:raise ValueError('Missing predefined synthetic root')
        visit(roots[0], True)
    return dict(names.values())


def calculation_references(raw):
    """Read plan owners from native Base/Leading rows, including cross-plan links."""
    return {owner for owner,_ in calculation_links(raw)}


def calculation_links(raw,*,owner_id=None):
    """Read (plan, value) pairs; a Displaced row belongs to the supplied owner."""
    links=set()
    try:_read(raw,'ChartOfCalculationTypes',links,owner_id)
    except (IndexError,TypeError,AttributeError,UnicodeError):raise ValueError('Invalid native calculation links') from None
    return links


def calculation_items(raw, owner_id, *, compiled=False):
    """Return verified item identities and ordered references with their native cells."""
    rows=[]
    try:_read(raw,'ChartOfCalculationTypes',calculation_owner=owner_id,calculation_rows=rows,compiled_calculation=compiled)
    except (IndexError,TypeError,AttributeError,UnicodeError):raise ValueError('Invalid native calculation items') from None
    return rows


def _calculation_table(value,width,*,compiled=False):
    if (not isinstance(value,list) or len(value)!=3 or s.val(value[0])!='#' or s.val(value[1])!=ids.value_type_id('PredefinedCalculationTable')
            or not isinstance(value[2],list) or len(value[2]) not in (3,4) or s.val(value[2][0])!='9'):
        raise ValueError('Invalid native calculation table value')
    if len(value[2])==4 and s.render(value[2][3])!='{0,0}':raise ValueError('Invalid native calculation table extension')
    schema,rows=value[2][1:3];count=number(schema[0])
    if (count not in (0,1,width) or len(schema)!=count+1 or s.val(rows[0])!='2' or number(rows[1])!=count
            or len(rows) not in (3+2*count,5+2*count)):
        raise ValueError('Invalid native calculation table schema')
    columns=[number(row[0]) for row in schema[1:]]
    pattern='{"Pattern",{"#",'+ids.value_type_id('PredefinedIdentity')+'}}'
    if any(len(row)!=5 or s.val(row[1])!='' or s.render(row[2])!=pattern or s.val(row[3])!='' or s.val(row[4])!='0' for row in schema[1:]):
        raise ValueError('Invalid native calculation reference column')
    offsets={number(rows[i+1]):number(rows[i]) for i in range(2,2+2*count,2)}
    if set(columns)!=set(range(1,count+1)) or len(set(columns))!=count or set(offsets)!=set(columns) or set(offsets.values())!=set(range(count)):
        raise ValueError('Invalid native calculation column mapping')
    items=rows[2+2*count]
    if not isinstance(items,list) or len(items)<2 or s.val(items[0])!='1' or number(items[1])!=len(items)-2:
        raise ValueError('Invalid native calculation row count')
    if len(rows)==5+2*count and (s.val(rows[-2])!='-1' or not s.val(rows[-1]).lstrip('-').isdecimal() or int(s.val(rows[-1])) < -1):
        raise ValueError('Invalid native calculation rowset tail')
    # Empty one-column Base/Leading tables occur in older compiler output and
    # contain no references. Nonempty native tables require plan + value UUIDs.
    if len(items)>2 and count!=width and not (compiled and width==2 and count==1):
        raise ValueError('Native calculation table requires plan and value columns')
    links=[];indexes=set()
    for row in items[2:]:
        if not isinstance(row,list) or len(row)!=4+count or s.val(row[0])!='2' or number(row[2])!=count or s.val(row[-1])!='0':
            raise ValueError('Invalid native calculation row')
        index=number(row[1])
        if index in indexes:raise ValueError('Duplicate native calculation row index')
        indexes.add(index);values=[typed_uuid(row[3+offsets[column]]) for column in range(1,count+1)]
        if s.ZERO in values:raise ValueError('Zero native calculation reference')
        links.append(tuple(values))
    return tuple(links)
