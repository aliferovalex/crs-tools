"""Read native tabular sections and their feature UUIDs."""
import json
import re
import uuid
from functools import lru_cache
from pathlib import Path
from crs_tools.formats import native_metadata as s

Q='{http://v8.1c.ru/8.3/MDClasses}';XR='{http://v8.1c.ru/8.3/xcf/readable}'


@lru_cache(maxsize=1)
def kinds():
    from crs_tools.metadata import metadata_structure
    return tuple(sorted({row['runtime_name'] for row in metadata_structure.classes().values()
                         if Path(__file__).with_name(row['runtime_name'].lower()+'_tabular_layout_851.json').is_file()}))


def layout(kind='Catalog'):
    if kind not in kinds():raise ValueError('Unsupported tabular owner kind')
    return json.loads(Path(__file__).with_name(kind.lower()+'_tabular_layout_851.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def attribute_collection_ids():
    return frozenset(layout(kind)['attribute_collection_id'] for kind in kinds())


def collection(source,kind='Catalog'):
    profile=layout(kind);row=source[profile.get('slot',5)]
    if not isinstance(row,list) or len(row)<2 or s.val(row[0])!=profile['collection_id'] or int(s.val(row[1]))!=len(row)-2:raise ValueError('Unsupported tabular section collection')
    return row[2:]


def common(entry):
    try:
        header=entry[0]
        properties=header[1]
        shape=s.val(header[0]),len(header)
        if (len(entry)!=3 or shape not in (('2',3),('2',4),('1',2),('1',3),('1',4),('0',2))
                or len(properties)!=9 or s.val(properties[0])!='11' or s.val(entry[1])!='1'):
            raise ValueError('Unsupported TabularSection layout')
        return properties[5][1]
    except (IndexError,TypeError):raise ValueError('Unsupported TabularSection layout') from None


def attribute_row(entry):
    common(entry);row=entry[2]
    if not isinstance(row,list) or len(row)<2 or s.val(row[0]) not in attribute_collection_ids() or int(s.val(row[1]))!=len(row)-2:raise ValueError('Unsupported TabularSection Attribute collection')
    return row


def attributes(entry):
    return attribute_row(entry)[2:]


def feature_ids(entry):
    return [s.val(common(entry)[1][2])]+[s.val(a[0][1][1][1][1][2]) for a in attributes(entry)]


def generated_types(body,kind,identity,features,*,owner_ids=()):
    """Read the section and row TypeId/ValueId pairs from a proven owner."""
    groups=section_identities(body,kind,identity,features,owner_ids=owner_ids)
    return {name:pairs for name,(_,pairs) in groups.items()}


def section_identities(body,kind,identity,features,*,owner_ids=()):
    """Read each section UUID and its ordered generated pairs together."""
    from crs_tools.metadata.forms import native_form_profiles
    owner=native_form_profiles.owner_common(body,kind)
    try:actual=(str(uuid.UUID(s.val(owner[1][2]))),s.val(owner[2]))
    except (IndexError,TypeError):raise ValueError('Invalid native tabular owner identity') from None
    if actual!=(identity.object_id,identity.name):raise ValueError('Native tabular owner identity differs from metadata')
    result={};names=set();section_ids=set();seen={s.ZERO,identity.object_id,*features,*owner_ids}
    for section in collection(body,kind):
        node=common(section)
        if (not isinstance(node,list) or len(node)<3 or s.val(node[0])!='3'
                or not isinstance(node[1],list) or len(node[1])!=3 or s.val(node[1][0])!='1'):
            raise ValueError('Invalid native tabular section identity')
        oid=str(uuid.UUID(s.val(node[1][2])));name=s.val(node[2])
        if (oid==s.ZERO or oid not in features or oid in section_ids or not node[2].quoted
                or not re.fullmatch(r'[^\W\d]\w{0,79}',name) or name.casefold() in names):
            raise ValueError('Invalid or ambiguous native tabular section identity')
        slots=section[0][1][1:5]
        if any(not isinstance(value,s.Atom) or value.quoted for value in slots):
            raise ValueError('Invalid native tabular generated UUIDs')
        values=tuple(str(uuid.UUID(s.val(value))) for value in slots)
        if len(set(values))!=4 or seen.intersection(values):raise ValueError('Invalid native tabular generated UUIDs')
        section_ids.add(oid);names.add(name.casefold());seen.update(values);result[name]=(oid,values)
    return result
