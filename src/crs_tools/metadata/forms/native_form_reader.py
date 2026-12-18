"""Read native managed form interfaces and owner binding paths."""
import uuid
from crs_tools.formats import native_metadata as s

NS = 'http://v8.1c.ru/8.3/xcf/logform'
CORE = 'http://v8.1c.ru/8.1/data/core'
Q = '{' + NS + '}'
SECTION_SLOTS = {3:'Attributes',4:'Parameters',5:'Commands'}
DYNAMIC_LIST_TABLE_TYPE = 'fc01b5df-97fe-449b-83d4-218a090e681e'
STANDARD_PERIOD_TYPE = '2fdc88ec-7c9b-43cd-8ba5-873f043bdd88'
VALUE_LIST_TYPE = '4772b3b4-f4a3-49c0-a1a5-8cb5961511a3'
VALUE_LIST_ITEM_FIELDS = {'Value':0,'Presentation':1,'Check':2,'Picture':3}
VALUE_LIST_PROPERTIES = {'ValueType':-1,'RowsCount':100000000}


class ObjectPaths(dict):
    """Native paths plus the set of bindings that represent tabular collections."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.tables=set()
        self.inline_slots={}
        self.value_lists=set()
        self.list_members={}
        self.list_properties={}
        self.types={}
        self.references={}
        self.aggregates={}
        self.aggregate_columns={}
        self.main_types={}
        self.main_collections=set()
        self.self_references=set()
        self.value_members=set()
        self.platform_branches=set()

    def set_value_type(self, path, pattern):
        self.types[path] = scalar_type(pattern)
        target=single_reference_id(pattern)
        if target is not None:
            self.references[path]=target
        if target==STANDARD_PERIOD_TYPE:
            self.value_members.update(path+'.'+member for member in ('Variant','StartDate','EndDate'))
        if target==VALUE_LIST_TYPE:
            self.value_lists.add(path)
            prefix=self[path][1:]
            for name,marker in VALUE_LIST_ITEM_FIELDS.items():
                self.list_members[path+'.'+name]=[s.atom(len(prefix)+1),*prefix,[s.atom(marker)]]
            for name,marker in VALUE_LIST_PROPERTIES.items():
                self.list_properties[path+'.'+name]=[s.atom(len(prefix)+1),*prefix,[s.atom(marker)]]

    def resolves(self, path, *, table=False):
        """Check native fields, structured values and standard self references."""
        available = self.tables if table else self
        while path not in available:
            if not table and (path in self.value_members or any(
                    path==branch or path.startswith((branch+'.',branch+'[')) for branch in self.platform_branches)):
                return True
            owner, _, relative = path.partition('.')
            first, _, rest = relative.partition('.')
            if not rest or owner+'.'+first not in self.self_references:
                return False
            path = owner+'.'+rest
        return True

    def binding(self, path):
        for bindings in (self,self.aggregates,self.list_members,self.list_properties):
            if path in bindings:
                return bindings[path]
        return None

    def collection_property(self, path):
        return path not in self and (path in self.aggregates or path in self.list_properties)


def scalar_type(pattern):
    if isinstance(pattern,list) and len(pattern)==2 and isinstance(pattern[1],list) and pattern[1] and isinstance(pattern[1][0],s.Atom):return s.val(pattern[1][0])
    return None


def single_reference_id(pattern):
    if (scalar_type(pattern)!='#' or not isinstance(pattern[0],s.Atom) or s.val(pattern[0])!='Pattern'
            or len(pattern[1])!=2 or not isinstance(pattern[1][1],s.Atom) or pattern[1][1].quoted):
        return None
    try:
        value=str(uuid.UUID(s.val(pattern[1][1])))
    except ValueError:
        return None
    return value if value!=s.ZERO else None


def tabular_paths(owner,kind,paths):
    from crs_tools.metadata import native_tabular as tabular
    from crs_tools.metadata.forms import native_form_bindings as bindings
    profile=bindings.profile()
    aggregates=profile['tabular_aggregates']
    for entry in tabular.collection(owner,kind):
        common=tabular.common(entry);name='Object.'+s.val(common[2]);oid=s.val(common[1][2])
        if name in paths:raise ValueError('Ambiguous tabular form binding')
        paths[name]=s.Parser('{2,{1},{0,'+oid+'}}').documents()[0];paths.tables.add(name)
        paths.aggregates[name+'.RowsCount']=[s.atom(3),*paths[name][1:],[s.atom(aggregates['rows_count'])]]
        for column,(code,type_code) in profile['tabular_standard_fields'].items():
            field=name+'.'+column
            paths[field]=[s.atom(3),[s.atom(1)],[s.atom(0),s.atom(oid)],[s.atom(code)]]
            paths.types[field]=type_code
        for attr in tabular.attributes(entry):
            common=attr[0][1][1][1];column=s.val(common[2]);field=name+'.'+column
            if any(field.casefold()==key.casefold() for key in paths):raise ValueError('Ambiguous tabular attribute form binding')
            paths[field]=s.Parser('{3,{1},{0,'+oid+'},{0,'+s.val(common[1][2])+'}}').documents()[0]
            paths.aggregate_columns[name+'.Total'+column]=field
            paths.aggregates[name+'.Total'+column]=[s.atom(3),*paths[name][1:],
                                                     [s.atom(aggregates['column_total']),common[1][2]]]
            paths.set_value_type(field,attr[0][1][1][2])
    return paths


def object_paths(owner,kind):
    from crs_tools.metadata.forms import native_form_bindings as bindings
    profile=bindings.owners().get(kind,{})
    if 'inline_groups' in profile:
        result=ObjectPaths()
        if owner is not None:
            bindings.attach_types(result,owner,kind);bindings.register_fields(result,owner,kind)
            if profile.get('tabular_sections'):tabular_paths(owner,kind,result)
        return result
    return bindings.attach_types(_object_paths(owner,kind),owner,kind)


def _object_paths(owner,kind):
    if kind=='CommonForm':return ObjectPaths()
    if kind in ('DataProcessor','Report'):return ObjectPaths()
    from crs_tools.metadata.forms import native_form_profiles as profiles
    if kind in profiles.KINDS:return ObjectPaths()
    raise ValueError('Unsupported form owner kind')


class _BundleParser(s.Parser):
    """Read native form gaps without changing strict repository metadata parsing.

    Designer can emit unquoted empty fields inside an interface (`,,`). The
    tree is used only to discover links; application bytes are never rendered
    or rewritten from it. The enclosing parser consumes each separator.
    """
    def value(self,depth=0):
        self.whitespace()
        if 0<depth<=128 and self.text[self.pos:self.pos+1]==',':
            return s.Atom('',False,self.pos,self.pos)
        return super().value(depth)


def bundle(raw):
    docs = _BundleParser(raw.decode('utf-8-sig')).documents()
    if (len(docs)!=1 or not isinstance(docs[0],list) or len(docs[0])<3
            or s.val(docs[0][0]) not in ('3','4') or not isinstance(docs[0][1],list)
            or not isinstance(docs[0][2],s.Atom) or not docs[0][2].quoted):
        raise ValueError('Unsupported managed form bundle')
    return docs[0]


def adopted_layout(raw):
    """Expose the local layout and a structural snapshot of the inherited form."""
    form=bundle(raw)
    if len(form)!=11:
        return None
    base=form[9]
    if (s.render(form[0])!='4' or s.render(form[8])!='1' or s.render(form[10])!='0'
            or not isinstance(base,list) or len(base)!=10 or s.render(base[0])!='4'
            or not isinstance(base[1],list) or not isinstance(base[2],s.Atom) or not base[2].quoted):
        raise ValueError('Unsupported inherited managed form layout')
    attribute_entries(base)
    text=raw.decode('utf-8-sig')
    separator=text[base.end:].lstrip()
    if not separator.startswith(','):
        raise ValueError('Invalid inherited managed form separator')
    local=(text[:base.start]+separator[1:]).encode('utf-8')
    return local,s.render(base)


def form_event_identities(row):
    """Return only the UUID atoms from a complete event dispatch table."""
    if not isinstance(row,list) or not row:
        return ()
    size=s.render(row[0])
    if not size.isascii() or not size.isdecimal() or len(size)>len(str(len(row))):
        return ()
    count=int(size)
    if not count or len(row)<5*count+3:
        return ()
    end=1+2*count
    names=row[1:end:2]
    handlers=row[2:end:2]
    if (not all(isinstance(item,s.Atom) and not item.quoted for item in names)
            or not all(isinstance(item,s.Atom) and item.quoted for item in handlers)
            or tuple(map(s.render,row[end:end+2]))!=('1','0')):
        return ()
    identifiers=[s.val(item) for item in names]
    try:
        if len(set(identifiers))!=count or any(str(uuid.UUID(key))!=key or key==s.ZERO for key in identifiers):
            return ()
    except ValueError:
        return ()
    position=end+2
    repeated=[]
    for key in identifiers:
        if position+3>len(row):
            return ()
        event,call_type,number=map(s.render,row[position:position+3])
        if (event!=key or call_type not in ('0','1','2') or not number.isascii()
                or not number.isdecimal() or len(number)>len(str(len(row)))):
            return ()
        handlers_count=int(number)
        following=position+3+2*(handlers_count-1)
        if not handlers_count or following>len(row):
            return ()
        for handler,mode in zip(row[position+3:following:2],row[position+4:following:2]):
            if not isinstance(handler,s.Atom) or not handler.quoted or s.render(mode) not in ('0','1','2'):
                return ()
        repeated.append(row[position])
        position=following
    return (*names,*repeated) if position==len(row) else ()


def interface(raw):
    """Read the outer attribute table independently of the inner UI revision.

    The UI header belongs to ibcmd. Owner/type proofs use only the checked
    attribute table in revision 3 or 4; reverse export verifies the full UI.
    """
    row=bundle(raw)
    attribute_entries(row)
    return row


def attribute_entries(form):
    if (not isinstance(form,list) or not form or not isinstance(form[0],s.Atom)
            or (s.val(form[0]),len(form)) not in (('3',10),('4',10),('4',7))):
        raise ValueError('Unsupported managed interface layout')
    table=form[3]
    if (not isinstance(table,list) or len(table)<2 or not isinstance(table[0],s.Atom) or s.val(table[0])!='4'
            or not isinstance(table[1],s.Atom) or not s.val(table[1]).isdecimal()):
        raise ValueError('Unsupported managed attribute table')
    count=int(s.val(table[1]));entries=table[2:2+count]
    if len(entries)!=count:raise ValueError('Incomplete managed attribute table')
    for entry in entries:
        if (not isinstance(entry,list) or len(entry)<16 or not isinstance(entry[0],s.Atom) or s.val(entry[0])!='9'
                or not isinstance(entry[10],s.Atom) or s.val(entry[10]) not in ('0','1')):
            raise ValueError('Unsupported managed attribute entry')
    return entries


def counted_rows(values, offset, label):
    if offset >= len(values) or not isinstance(values[offset], s.Atom) or not s.val(values[offset]).isdecimal():
        raise ValueError('Unsupported managed form '+label)
    count = int(s.val(values[offset]))
    rows = values[offset+1:offset+1+count]
    if len(rows) != count or any(not isinstance(row, list) for row in rows):
        raise ValueError('Incomplete managed form '+label)
    return rows


def attribute_identities(entries):
    identities = []
    for row in entries:
        if (not isinstance(row[1],list) or len(row[1])!=1
                or not isinstance(row[3],s.Atom) or not row[3].quoted):
            raise ValueError('Unverified managed form attribute identities')
        number = s.render(row[1][0])
        if not number.isascii() or not number.isdecimal():
            raise ValueError('Unverified managed form attribute number')
        identities.append((number,s.val(row[3])))
    if (len({number for number,_ in identities})!=len(identities)
            or len({name.casefold() for _,name in identities})!=len(identities)):
        raise ValueError('Duplicate managed form attribute identities')
    return identities


def additional_column_groups(form, attribute_count):
    for group in counted_rows(form[3], 2+attribute_count, 'additional column groups'):
        if (len(group) < 3 or not isinstance(group[0], s.Atom) or s.val(group[0]) != '0'
                or not isinstance(binding := group[1], list) or len(binding) < 3
                or not isinstance(binding[0], s.Atom) or s.val(binding[0]) != str(len(binding)-1)):
            raise ValueError('Unsupported managed form additional column binding')
        yield s.render(binding[1]), group


def column_entries(form, attribute, attribute_count):
    """Return column rows of one checked attribute, separated by binding kind."""
    for row in counted_rows(attribute, 13, 'columns'):
        yield False, row
    for identity, group in additional_column_groups(form, attribute_count):
        if identity == s.render(attribute[1]):
            for row in counted_rows(group, 2, 'additional columns'):
                yield True, row


def parameter_entries(form):
    """Read the named parameter table independently of the managed controls."""
    table = form[4]
    if not isinstance(table, list) or not table or not isinstance(table[0], s.Atom) or s.val(table[0]) != '0':
        raise ValueError('Unsupported managed form parameter table')
    return counted_rows(table, 1, 'parameters')


def binding_components(row, offset):
    return tuple(s.render(segment) for segment in row[offset:])


def bound_chains(form, main_types):
    """Return the component signatures of paths rooted in a known main type."""
    entries = [entry for entry in attribute_entries(form)
               if s.val(entry[10])=='1' and single_reference_id(entry[5]) in main_types]
    return set().union(*chains_for_entries(form,entries).values())


def chains_for_entries(form, entries):
    """Read UI and UseAlways chains separately for each chosen attribute ID."""
    chains = {s.render(entry[1]):set() for entry in entries}
    if len(chains)!=len(entries):
        raise ValueError('Duplicate native form attribute ID')
    if not chains:
        return chains

    def segments(row, offset):
        if (not isinstance(row,list) or len(row)<offset+1 or not isinstance(row[0],s.Atom)
                or s.val(row[0])!=str(len(row)-1)):
            return ()
        return binding_components(row,offset)

    for entry in entries:
        key=s.render(entry[1])
        block=entry[8]
        if (isinstance(block,list) and len(block)>=2 and all(isinstance(item,s.Atom) for item in block[:2])
                and s.val(block[0])=='0' and s.val(block[1])==str(len(block)-2)):
            chains[key].update(chain for row in block[2:] if (chain:=segments(row,1)))
    pending=[form[1],form[3]]
    while pending:
        row=pending.pop()
        if len(row)>=3 and isinstance(row[1],list) and len(row[1])==1:
            key=s.render(row[1])
            if key in chains and (chain:=segments(row,2)):
                chains[key].add(chain)
        pending.extend(item for item in row if isinstance(item,list))
    return chains


def dynamic_list_tables(form):
    """Read the table UUID of each native dynamic-list attribute."""
    from crs_tools.metadata import metadata_type_sets

    pattern='{"Pattern",{"#",'+metadata_type_sets.profile()[metadata_type_sets.DYNAMIC_LIST]+'}}'
    result={}
    for entry in attribute_entries(form):
        if s.render(entry[5])!=pattern:continue
        if not isinstance(entry[3],s.Atom):raise ValueError('Invalid native dynamic list name')
        name=s.val(entry[3]);properties=entry[14]
        if not name or name in result or not isinstance(properties,list) or len(properties)<2:
            raise ValueError('Invalid native dynamic list attributes')
        if (len(properties)%2 or not all(isinstance(key,s.Atom) for key in properties[:2]+properties[2::2])
                or s.val(properties[0])!='0' or s.val(properties[1])!=str((len(properties)-2)//2)):
            raise ValueError('Invalid native dynamic list settings')
        tables=[value for key,value in zip(properties[2::2],properties[3::2]) if s.val(key)=='MainTable']
        if len(tables)>1:raise ValueError('Duplicate native dynamic list main table')
        table_id=s.ZERO
        if tables:
            table=tables[0]
            if (not isinstance(table,list) or len(table)!=3 or not all(isinstance(value,s.Atom) for value in table)
                    or (s.val(table[0]),s.val(table[1]))!=('#',DYNAMIC_LIST_TABLE_TYPE)):
                raise ValueError('Invalid native dynamic list main table')
            value=s.val(table[2])
            if value!=s.ZERO:table_id=s.guid(value)
        result[name]=(s.val(entry[10]),table_id)
    return result
