"""Read native object identity paths and structured dependencies."""
from functools import lru_cache
from uuid import UUID

import xml_namespaces
import native_metadata as s

Q='{'+xml_namespaces.MD+'}'


def at(node,path):
    for slot in path:node=node[slot]
    return node


def common_path(layout):
    return layout.get('common_path',[1,layout.get('common_slot',9)]+([] if layout.get('common_direct') else [1]))


def common_identity_uuid(row):
    """Recognize the common property identity prefix in measured revisions."""
    if not isinstance(row,list) or len(row)<3 or not isinstance(row[0],s.Atom):return None
    identity=row[1]
    if not isinstance(identity,list) or len(identity)!=3 or not all(isinstance(value,s.Atom) for value in identity):
        return None
    revision=s.val(row[0]);marker=s.val(identity[0])
    if revision=='3' and marker=='1':
        return s.val(identity[2])
    if ((revision,marker,len(row)) in (('1','0',7),('2','1',8)) and s.val(identity[1])=='0'
            and not any(value.quoted for value in (row[0],*identity))):
        return s.val(identity[2])
    return None


def extension_registration_target(common):
    """Return the base UUID after a counted native extension registration list."""
    if len(common)<9 or (len(common)-9)%2:
        return None
    name=common[2]
    tail=common[5:]
    if (not isinstance(name,s.Atom) or not name.quoted or not s.val(name)
            or not all(isinstance(item,s.Atom) and not item.quoted for item in tail)):
        return None
    if [s.val(item) for item in tail[:2]]!=['1',str((len(common)-9)//2)] or s.val(tail[-1])!='0':
        return None
    for identity,flag in zip(tail[2:-2:2],tail[3:-2:2]):
        value=s.val(identity)
        try:
            uuid_value=str(UUID(value))
        except ValueError:
            return None
        if uuid_value==s.ZERO or uuid_value!=value.lower() or not (s.val(flag).isascii() and s.val(flag).isdecimal()):
            return None
    value=s.val(tail[-2])
    try:
        target=str(UUID(value))
    except ValueError:
        return None
    return target if target==value.lower() else None


def language_code_field(documents, identity):
    # The measured Language body contains a common declaration and a code.
    if len(documents)==1 and isinstance(documents[0],list) and len(documents[0])==3:
        tag,wrapper,children=documents[0]
        if (isinstance(tag,s.Atom) and not tag.quoted and s.val(tag)=='1'
                and isinstance(children,s.Atom) and not children.quoted and s.val(children)=='0'
                and isinstance(wrapper,list) and len(wrapper)==3 and wrapper[1] is identity):
            marker,_,code=wrapper
            if (isinstance(marker,s.Atom) and not marker.quoted and s.val(marker)=='0'
                    and isinstance(code,s.Atom) and code.quoted and s.val(code)):
                return code
    raise ValueError('Native language has no verified LanguageCode')


def language_code(documents, identity):
    return s.val(language_code_field(documents,identity))


def stored_collections(body,kind,extra_classes=()):
    """Locate schema-declared stored child collections by their class UUID."""
    import uuid,metadata_structure
    classes={row['item_class_id'] for row in metadata_structure.profile(kind)['collections'] if row['storage']=='stored_name' and row.get('item_class_id')}
    classes.update(extra_classes)
    result={};seen=set()
    def walk(node):
        if not isinstance(node,list):return
        if node and isinstance(node[0],s.Atom) and s.val(node[0]) in classes:
            cls=s.val(node[0])
            if cls in result or len(node)<2 or not isinstance(node[1],s.Atom) or s.val(node[1])!=str(len(node)-2):raise ValueError('Invalid native stored child collection')
            values=[]
            for child in node[2:]:
                if not isinstance(child,s.Atom):raise ValueError('Invalid stored child UUID')
                oid=str(uuid.UUID(s.val(child)))
                if oid==s.ZERO or oid in seen:raise ValueError('Duplicate/zero stored child UUID')
                seen.add(oid);values.append(oid)
            result[cls]=values;return
        for child in node:walk(child)
    walk(body);return result


def metadata_reference_uuid(node):
    """Read a UUID only from a confirmed native MDObjectRef value."""
    from metadata_identifiers import value_type_id

    def matches(atom,value,quoted=False):
        return isinstance(atom,s.Atom) and atom.quoted==quoted and atom.value.lower()==value

    if (isinstance(node,list) and len(node)==3 and matches(node[0],'#',True)
            and matches(node[1],value_type_id('MDObjectRef'))
            and isinstance(node[2],list) and len(node[2])==2 and matches(node[2][0],'1')
            and isinstance(node[2][1],s.Atom) and not node[2][1].quoted):
        return str(UUID(s.val(node[2][1])))
    return None


def plain_token(atom, text=None):
    return isinstance(atom, s.Atom) and not atom.quoted and (text is None or s.val(atom) == text)


def assignment_reference_atoms(documents, oid, kind, properties, platform='8.5.1.1529'):
    """Read verified scalar assignments from the owning object's layout."""
    import native_form_roles
    import native_object_profiles
    import native_references

    body, = documents
    layout = native_references.generated_layout(body, native_object_profiles.layout(kind, platform))
    if common_identity_uuid(at(body, common_path(layout))) != oid:
        raise ValueError('Native assignment owner identity differs from its stored UUID')
    rules = layout.get('reference_values', {})
    omitted = native_form_roles.omitted_properties(kind,body)
    result = {}
    for name in properties:
        if name in rules and name not in omitted:
            identity = at(body, rules[name]['path'])
            if not plain_token(identity):
                raise ValueError('Unsupported native assignment '+kind+'.'+name)
            result[name] = identity
    return result


def assignment_references(documents, oid, kind, properties, platform):
    fields = assignment_reference_atoms(documents, oid, kind, properties, platform)
    return {name: str(UUID(s.val(atom))) for name, atom in fields.items()}


ASSIGNMENT_LAYOUTS={
    'BusinessProcess':(8,'5',49,'30',{'Task':25}),
    'Task':(9,'6',52,'33',{'Addressing':25,'MainAddressingAttribute':26,'CurrentPerformer':29}),
}
TASK_ADDRESSING_COMPANIONS=(
    '00000000-0000-0000-2009-000020000000',
    '00000000-0020-0000-2000-000000000000',
)
TASK_ADDRESSING_COMPANION_SLOTS=slice(13,15)


def declaration_assignment_fields(documents, oid, kind):
    """Validate the envelope and UUID slots for scalar declaration assignments."""
    count,marker,size,revision,slots=ASSIGNMENT_LAYOUTS[kind]
    body,=documents
    if not isinstance(body,list) or len(body)!=count or not plain_token(body[0],'1') or not plain_token(body[2],marker):
        raise ValueError(f'Unsupported native {kind} assignment layout: {oid}')
    fields=body[1]
    if (not isinstance(fields,list) or len(fields)!=size or not plain_token(fields[0],revision)
            or common_identity_uuid(fields[1])!=oid):
        raise ValueError(f'Unsupported native {kind} assignment identity: {oid}')
    result={field:fields[slot] for field,slot in slots.items()}
    if any(not plain_token(atom) or str(UUID(s.val(atom)))!=s.val(atom).lower() for atom in result.values()):
        raise ValueError(f'Invalid native {kind} assignment UUID: {oid}')
    return result


def task_addressing_companions(documents, active, *, verify=False, reset=False):
    fields=documents[0][1]
    atoms=fields[TASK_ADDRESSING_COMPANION_SLOTS]
    zero=(s.ZERO,s.ZERO)
    if not all(plain_token(atom) for atom in atoms) or tuple(map(s.val,atoms)) not in (zero,TASK_ADDRESSING_COMPANIONS):
        raise ValueError('Invalid native Task addressing companion fields')
    populated=active & {'MainAddressingAttribute','CurrentPerformer'}
    if verify:
        if populated and tuple(map(s.val,atoms))!=TASK_ADDRESSING_COMPANIONS:
            raise ValueError('Native Task override lacks its addressing companions')
    elif populated or reset:
        values=TASK_ADDRESSING_COMPANIONS if populated else zero
        for atom,value in zip(atoms,values):
            atom.value=value


def metadata_reference_list_values(row, *, wrapped=False):
    """Read ordered UUIDs from a checked native metadata reference list."""
    if not isinstance(row, list) or len(row) < 2 or not plain_token(row[0], '0') or not plain_token(row[1], str(len(row)-2)):
        raise ValueError('Unsupported native metadata reference list')
    result = []
    for cell in row[2:]:
        value = metadata_reference_uuid(cell)
        if value is None and wrapped and isinstance(cell, list) and len(cell) == 3:
            data = cell[2]
            if (isinstance(cell[0], s.Atom) and cell[0].quoted and s.val(cell[0]) == '#'
                    and plain_token(cell[1]) and isinstance(data, list) and len(data) == 2 and plain_token(data[0], '0')):
                UUID(s.val(cell[1]))
                value = metadata_reference_uuid(data[1])
        if value is None:
            raise ValueError('Unsupported native metadata list item')
        result.append(value)
    return tuple(result)


def metadata_reference_list_ids(row, *, wrapped=False):
    return set(metadata_reference_list_values(row,wrapped=wrapped))


FUNCTIONAL_OPTION_FIELDS={
    'FunctionalOption':{'Location':2,'Content':3,'PrivilegedGetMode':4},
    'FunctionalOptionsParameter':{'Use':2},
}


def functional_option_fields(documents,oid,kind):
    """Locate the fields of a functional option or option parameter by identity."""
    if len(documents)!=1 or not isinstance(documents[0],list) or len(documents[0])!=3:
        raise ValueError('Unsupported native functional option declaration')
    version,fields,children=documents[0]
    revision='2' if kind=='FunctionalOption' else '0'
    if (not plain_token(version,'1') or not plain_token(children,'0') or not isinstance(fields,list)
            or len(fields)!=2+len(FUNCTIONAL_OPTION_FIELDS[kind]) or not plain_token(fields[0],revision)
            or common_identity_uuid(fields[1])!=oid):
        raise ValueError('Unsupported native functional option identity')
    return fields


TYPE_PATTERN_LAYOUTS={
    'CommonCommand':((((),'1',3),((1,),'2',2),((1,1),'1',3),((1,1,2),'9',13)),9,8),
    'CommonAttribute':((((),'1',3),((1,),'5',15),((1,1),'27',2),((1,1,1),'2',3)),1,2),
    'Constant':((((),'1',3),((1,),'16',2),((1,1),'27',2),((1,1,1),'2',3)),1,2),
    'DefinedType':((((),'1',3),((1,),'0',5)),3,4),
    'SessionParameter':((((),'1',3),((1,),'1',2),((1,1),'2',3)),1,2),
}


def declaration_type_property(kind):
    return 'CommandParameterType' if kind=='CommonCommand' else 'Type'


def declaration_type_pattern(documents,oid,kind):
    """Locate a type pattern in a verified standalone declaration."""
    if len(documents)!=1:
        raise ValueError(f'Invalid native {kind} documents')
    body,=documents
    layout,common_slot,type_slot=TYPE_PATTERN_LAYOUTS[kind]
    for path,marker,size in layout:
        fields=at(body,path)
        if not isinstance(fields,list) or len(fields)<size or not plain_token(fields[0],marker):
            raise ValueError(f'Unsupported native {kind} Type layout')
    if common_identity_uuid(fields[common_slot])!=oid:
        raise ValueError(f'Invalid native {kind} Type owner')
    pattern=fields[type_slot]
    if (not isinstance(pattern,list) or not pattern or not isinstance(pattern[0],s.Atom)
            or not pattern[0].quoted or s.val(pattern[0])!='Pattern'):
        raise ValueError(f'Invalid native {kind} Type pattern')
    return pattern


def webservice_declaration(documents, oid, platform):
    """Return the checked WebService body and its layout."""
    from native_object_profiles import layout

    body, = documents
    if (not isinstance(body, list) or len(body) != 4 or not plain_token(body[0], '1')
            or not plain_token(body[2], '1') or not isinstance(fields := body[1], list)
            or len(fields) != 8 or not plain_token(fields[0], '4')):
        raise ValueError('Unsupported native WebService declaration')
    profile = layout('WebService', platform)
    if common_identity_uuid(at(body, common_path(profile))) != oid:
        raise ValueError('Unexpected native WebService identity')
    return body, profile


def webservice_package_ids(documents, oid, platform):
    """Read package UUIDs from the verified WebService header."""
    body, profile = webservice_declaration(documents, oid, platform)
    path = profile['reference_lists']['XDTOPackages']['path']
    return metadata_reference_list_ids(at(body, path))


def webservice_operations(documents, oid, name, platform):
    """Read named operation UUIDs only from the owner's native collection."""
    import native_inline

    body, profile = webservice_declaration(documents, oid, platform)
    if s.val(at(body, common_path(profile))[2]) != name:
        raise ValueError('Unexpected native WebService name')
    operations = profile['structured_collections']['Operation']
    result, identities = {}, set()
    for row in native_inline.entries(body, operations):
        if (not isinstance(row, list) or len(row) != 3 or not plain_token(row[1], '1')
                or not isinstance(fields := row[0], list) or len(fields) != 7 or not plain_token(fields[0], '1')):
            raise ValueError('Unsupported native WebService operation')
        common = at(row, common_path(operations))
        identity = common_identity_uuid(common)
        if not identity or not isinstance(common[2], s.Atom) or not common[2].quoted or not s.val(common[2]):
            raise ValueError('Unexpected native WebService operation identity')
        label = s.val(common[2])
        identity = str(UUID(identity))
        if identity == s.ZERO or label in result or identity in identities:
            raise ValueError('Duplicate or empty native WebService operation')
        result[label] = identity
        identities.add(identity)
    return result


def filter_criterion_fields(documents, oid):
    """Check the native criterion header shared by its type and references."""
    from native_form_roles import profiles

    profile = profiles()['FilterCriterion']
    if len(documents) != 1 or not isinstance(documents[0], list):
        return None
    body = documents[0]
    if (len(body) != profile['body_size'] or not plain_token(body[0], profile['body_version'])
            or not plain_token(body[2], str(len(body)-3))):
        return None
    fields = body[1]
    if (not isinstance(fields, list) or len(fields) != 13 or not plain_token(fields[0], profile['header_version'])
            or not isinstance(common := fields[5], list) or len(common) != 3 or not plain_token(common[0], '2')):
        return None
    if common_identity_uuid(common[1]) != oid:
        raise ValueError('Native filter criterion identity differs from its stored UUID')
    return fields


def filter_criterion_reference_lists(documents, oid):
    from metadata_identifiers import class_id
    from native_form_roles import profiles

    fields = filter_criterion_fields(documents, oid)
    if fields is None:
        return set(), {}
    body = documents[0]
    forms = set(stored_collections(body, 'FilterCriterion').get(class_id('FilterCriterionForm'), ()))
    selectors = {}
    for role, path in profiles()['FilterCriterion']['properties'].items():
        value = at(body, path)
        if plain_token(value):
            identity = str(UUID(s.val(value)))
            if identity in forms:
                selectors[role] = {identity}
    return metadata_reference_list_ids(fields[6]), selectors


JOURNAL_COLUMNS = '5aee69df-0513-4c6c-9815-103102471712'
SEQUENCE_DIMENSIONS = '437488c0-35e2-11d6-a3c7-0050bae0a776'
DOCUMENT_COLLECTION_CHILDREN = {'DocumentJournal':'Column','Sequence':'Dimension'}


def document_collection_fields(documents, oid, kind):
    body, = documents
    journal = kind == 'DocumentJournal'
    revision, size = ('26', 17) if journal else ('6', 12)
    if (not isinstance(body, list) or len(body) < 3 or not plain_token(body[0], '1')
            or not plain_token(body[2], str(len(body)-3)) or not isinstance(fields := body[1], list)
            or len(fields) != size or not plain_token(fields[0], revision)):
        raise ValueError('Unsupported native '+kind+' declaration')
    common = at(fields, (3, 1) if journal else (7, 1))
    if common_identity_uuid(common) != oid:
        raise ValueError('Unexpected native '+kind+' identity')
    return fields


DECLARATION_REFERENCE_SLOTS = {
    'ChartOfCalculationTypes': {'BaseCalculationTypes': (1, 28)},
    'DocumentJournal': {'RegisteredDocuments': (6,)},
    'FilterCriterion': {'Content': (6,), 'Type': (5, 2)},
    'Sequence': {'Documents': (8,), 'RegisterRecords': (9,)},
}


def declaration_reference_fields(documents, oid, kind, platform=None):
    """Return the checked native containers of supported reference properties."""
    if kind=='ChartOfCalculationTypes':
        import native_object_profiles
        import native_references

        fields,=documents
        profile=native_references.generated_layout(fields,native_object_profiles.layout(kind,platform))
        if common_identity_uuid(at(fields,profile['common_path']))!=oid:
            raise ValueError('Invalid native calculation plan identity: '+oid)
    else:
        fields = (filter_criterion_fields(documents,oid) if kind=='FilterCriterion'
                  else document_collection_fields(documents,oid,kind))
    if fields is None:
        raise ValueError('Unsupported native '+kind+' reference layout')
    result={name:at(fields,path) for name,path in DECLARATION_REFERENCE_SLOTS[kind].items()}
    if any(not isinstance(value,list) for value in result.values()):
        raise ValueError('Unsupported native '+kind+' reference field')
    return result


def document_collection_rows(documents, oid, kind):
    """Read checked inline rows in native order, with their named field containers."""
    body, = documents
    fields = document_collection_fields(documents, oid, kind)
    journal = kind == 'DocumentJournal'
    marker = JOURNAL_COLUMNS if journal else SEQUENCE_DIMENSIONS
    group, = (row for row in body[3:] if isinstance(row, list) and row and plain_token(row[0], marker))
    if len(group) < 2 or not plain_token(group[1], str(len(group)-2)):
        raise ValueError('Unsupported native '+kind+' inline collection')
    rows = {}
    for wrapper in group[2:]:
        if (not isinstance(wrapper, list) or len(wrapper) != 2 or not isinstance(row := wrapper[0], list)
                or len(row) != 4 or not plain_token(row[0], '4' if journal else '0')):
            raise ValueError('Unsupported native '+kind+' inline row')
        if journal:
            common = row[1]
            values = {'References':row[2]}
        else:
            header = row[1]
            if not isinstance(header,list) or len(header)<2:
                raise ValueError('Unsupported native Sequence dimension layout')
            common = header[1]
            values = {'Type':header[2] if len(header)>2 else None, 'DocumentMap':row[2], 'RegisterRecordsMap':row[3]}
        identity = common_identity_uuid(common)
        if identity is None or len(common)<3 or not isinstance(common[2],s.Atom) or not common[2].quoted or not s.val(common[2]):
            raise ValueError('Unexpected native '+kind+' inline identity')
        identity = str(UUID(identity))
        if identity in rows:
            raise ValueError('Duplicate native '+kind+' inline identity')
        rows[identity] = s.val(common[2]),values
    return fields,group,rows


def document_collection_reference_lists(documents, oid, kind):
    """Read lists indexed by property and, for inline rows, by child UUID."""
    def verified_lists(properties):
        result = {}
        for name, row in properties.items():
            try:
                result[name] = metadata_reference_list_ids(row)
            except ValueError:
                continue
        return result

    fields,_,rows = document_collection_rows(documents,oid,kind)
    properties = verified_lists({name:at(fields,path) for name,path in DECLARATION_REFERENCE_SLOTS[kind].items()})
    child = DOCUMENT_COLLECTION_CHILDREN[kind]
    children = {(child,identity):verified_lists({name:row for name,row in lists.items() if name!='Type'})
                for identity,(_,lists) in rows.items()}
    return properties, children


@lru_cache(maxsize=1)
def _accounting_flag_rules():
    from native_object_profiles import layout

    collections=layout('AccountingRegister')['inline_collections']
    return tuple(collections[name] for name in ('Dimension','Resource'))


def _accounting_flag_references(documents):
    """Read bare flag UUIDs from the verified accounting register field rows."""
    def plain(atom,value):
        return isinstance(atom,s.Atom) and not atom.quoted and s.val(atom)==value

    if len(documents)!=1:
        return
    body=documents[0]
    if not isinstance(body,list) or len(body)!=9 or not plain(body[0],'1'):
        return
    rules=_accounting_flag_rules()
    groups=[body[rule['slot']] for rule in rules]
    if any(not isinstance(group,list) or len(group)<2 or not plain(group[0],rule['class_id'])
           for group,rule in zip(groups,rules)):
        return
    for group,rule in zip(groups,rules):
        record=rule['accounting_flag_references']
        if not plain(group[1],str(len(group)-2)):
            raise ValueError('Invalid native accounting register field count')
        for wrapper in group[2:]:
            if (not isinstance(wrapper,list) or len(wrapper)!=2 or not isinstance(wrapper[0],list)
                    or len(wrapper[0])!=record['length'] or not plain(wrapper[0][0],record['marker'])):
                raise ValueError('Unsupported native accounting register flag layout')
            for slot in record['slots']:
                atom=wrapper[0][slot]
                if not isinstance(atom,s.Atom) or atom.quoted:
                    raise ValueError('Invalid native accounting register flag UUID')
                value=str(UUID(s.val(atom)))
                if s.val(atom).lower()!=value:
                    raise ValueError('Invalid native accounting register flag UUID')
                if value!=s.ZERO:
                    yield value


METHOD_HANDLER_LAYOUTS = {
    'EventSubscription': ('1', 6, 4),
    'ScheduledJob': ('2', 10, 6),
}


def method_handler(documents, kind):
    """Read the module and method from a measured handler layout."""
    def atom(value, text=None, *, quoted=False):
        return isinstance(value, s.Atom) and value.quoted == quoted and (text is None or s.val(value) == text)

    layout = METHOD_HANDLER_LAYOUTS.get(kind)
    if layout is None or len(documents) != 1 or not isinstance(documents[0], list) or len(documents[0]) != 3:
        return None
    revision, length, slot = layout
    version, properties, children = documents[0]
    if (not atom(version, '1') or not atom(children, '0')
            or not isinstance(properties, list) or len(properties) != length
            or not atom(properties[0], revision) or common_identity_uuid(properties[1]) is None):
        return None
    if kind == 'EventSubscription':
        source, event = properties[2:4]
        if not isinstance(source, list) or not source or not atom(source[0], 'Pattern', quoted=True) or not atom(event, quoted=True):
            return None
    else:
        description, key, use, predefined = properties[2:6]
        if (not atom(description, quoted=True) or not atom(key, quoted=True)
                or not all(atom(flag) and s.val(flag) in ('0', '1') for flag in (use, predefined))
                or not all(atom(count) and s.val(count).isascii() and s.val(count).isdecimal()
                           for count in properties[8:10])):
            return None
    module, method = properties[slot:slot+2]
    if not atom(module) or not atom(method, quoted=True):
        return None
    try:
        owner = str(UUID(s.val(module)))
    except ValueError:
        return None
    name = s.val(method)
    if owner == s.ZERO or owner != s.val(module).lower() or not name.isidentifier():
        return None
    return owner, name


def palette_color_field(documents):
    """Locate the compiled Color value in a palette declaration."""
    if len(documents) != 1 or not isinstance(documents[0], list) or len(documents[0]) != 3:
        return None
    version, properties, children = documents[0]
    if not plain_token(version, '1') or not plain_token(children, '0') or not isinstance(properties, list) or len(properties) != 3:
        return None
    revision, common, color = properties
    if (not plain_token(revision, '0') or common_identity_uuid(common) is None
            or not isinstance(color, list) or len(color) != 4 or not plain_token(color[0], '4')):
        return None
    return color


def palette_style_reference(documents):
    """Read the typed StyleItem UUID from a revision-4 palette colour."""
    color = palette_color_field(documents)
    if color is None:
        return None
    marker, variant, reference, tail = color
    if (not plain_token(variant, '3') or not plain_token(tail, '3')
            or not isinstance(reference, list) or len(reference) != 2 or not plain_token(reference[0], '0')
            or not plain_token(reference[1])):
        return None
    try:
        key = str(UUID(s.val(reference[1])))
    except ValueError:
        return None
    return key if key != s.ZERO and key == s.val(reference[1]).lower() else None


def metadata_reference_counts(documents, *, kind=None):
    """Count UUIDs in native MDObjectRef values and measured reference slots."""
    from collections import Counter

    counts=Counter(_accounting_flag_references(documents))
    handler = method_handler(documents, kind)
    if handler:
        counts[handler[0]] += 1
    if kind == 'PaletteColor':
        if style_item := palette_style_reference(documents):
            counts[style_item] += 1

    def visit(node):
        if not isinstance(node,list):return
        value=metadata_reference_uuid(node)
        if value is not None:
            counts[value]+=1
            return
        for child in node:visit(child)

    visit(documents)
    return counts


def subsystem_properties(documents):
    """Locate properties in a verified native Subsystem layout."""
    if len(documents)!=1:raise ValueError('Invalid native Subsystem documents')
    body=documents[0]
    if (not isinstance(body,list) or len(body)<3 or not isinstance(body[1],list)
            or len(body[1])!=9 or s.val(body[0])!='1' or s.val(body[1][0])!='22'):
        raise ValueError('Unsupported native Subsystem layout')
    return body[1]


def subsystem_content_field(documents):
    """Locate the ordered Subsystem Content container in a verified layout."""
    content=subsystem_properties(documents)[7]
    if (not isinstance(content,list) or len(content)<2 or s.val(content[0])!='0'
            or s.val(content[1])!=str(len(content)-2)):
        raise ValueError('Invalid native Subsystem Content count')
    return content


def subsystem_content_atoms(documents):
    """Return UUID tokens from the ordered, typed Subsystem Content field."""
    result=[]
    for node in subsystem_content_field(documents)[2:]:
        value=metadata_reference_uuid(node)
        if value is None:raise ValueError('Invalid native Subsystem Content reference')
        result.append((value,node[2][1]))
    return result


def subsystem_content(raw):
    """Read ordered references from the native Subsystem Content field."""
    return tuple(value for value,_ in subsystem_content_atoms(s.Parser(raw.decode('utf-8-sig')).documents()))


def reference_dependencies(source,layout,oid):
    """Mapped reference values and lists share one native dependency policy."""
    result={}
    for category in ('reference_values','reference_lists'):
        for rule in layout.get(category,{}).values():
            flag=rule.get('relation_flag',0)
            if flag is None:continue
            row=at(source,rule['path'])
            values=([s.val(at(item,rule['id_path'])) for item in row[2:]] if category=='reference_lists' else [s.val(row)])
            for key in values:
                if key!=s.ZERO and not (rule.get('exclude_self_dependency') and key==oid):result[key]=flag
    return result
