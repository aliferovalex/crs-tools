"""Typed references and repository link flags for CommonAttribute."""
import uuid

from crs_tools.formats.native_metadata import guid
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


MD='{'+xml_namespaces.MD+'}'
XR='{'+xml_namespaces.READABLE+'}'
USE={'Auto':'0','Use':'1','DontUse':'2'}
SEPARATION_SLOTS={'DataSeparationValue':7,'DataSeparationUse':8,'ConditionalSeparation':9}


def xml_nodes(owner):
    """Return only the whole declaration fields compiled as object identities."""
    properties=owner.find(MD+'Properties')
    if properties is None:
        return []
    fields=[MD+field for field in SEPARATION_SLOTS]
    item=MD+'Content/'+XR+'Item/'
    fields.extend(item+XR+field for field in ('Metadata','ConditionalSeparation'))
    return [node for field in fields for node in properties.findall(field)]


def descriptor(documents):
    if len(documents)!=1 or not isinstance(documents[0],list) or len(documents[0])!=3:
        raise ValueError('Unsupported native common attribute body')
    first,value,last=documents[0]
    if (not isinstance(value,list) or len(value)!=15
            or not all(isinstance(node,native.Atom) for node in (first,last,value[0]))
            or (native.val(first),native.val(value[0]),native.val(last))!=('1','5','0')):
        raise ValueError('Unsupported native common attribute descriptor')
    return value


def composition(value):
    """Map ordered member UUIDs to the stored use flag and condition UUID."""
    rows=value[2]
    if (not isinstance(rows,list) or len(rows)<2 or len(rows)%2
            or not all(isinstance(node,native.Atom) for node in rows[:2])
            or (native.val(rows[0]),native.val(rows[1]))!=('3',str((len(rows)-2)//2))):
        raise ValueError('Invalid native common attribute content')
    result={}
    for identity,entry in zip(rows[2::2],rows[3::2]):
        if (not isinstance(identity,native.Atom) or not isinstance(entry,list) or len(entry)!=3
                or not all(isinstance(node,native.Atom) for node in entry)
                or native.val(entry[0])!='2' or native.val(entry[1]) not in USE.values()):
            raise ValueError('Invalid native common attribute member')
        owner=guid(native.val(identity))
        if owner==native.ZERO or owner in result:
            raise ValueError('Duplicate or zero common attribute member')
        result[owner]=(native.val(entry[1]),str(uuid.UUID(native.val(entry[2]))))
    return result


def separation_values(value):
    result={}
    for name,slot in SEPARATION_SLOTS.items():
        reference=value[slot]
        if (not isinstance(reference,list) or len(reference)!=2
                or not all(isinstance(node,native.Atom) for node in reference) or native.val(reference[0])!='1'):
            raise ValueError('Invalid native common attribute separation reference: '+name)
        result[name]=str(uuid.UUID(native.val(reference[1])))
    return result


def roles(documents):
    """Read direct stored relations with separation taking precedence over membership."""
    value=descriptor(documents)
    members=composition(value)
    separation={conditional for _,conditional in members.values()}|set(separation_values(value).values())
    return {**dict.fromkeys(members,1),**dict.fromkeys(separation-{native.ZERO},0)}
