"""Repository updateInfo readers, UUID validation and stored child maps."""
import hashlib
from pathlib import Path
import uuid
import resource_limits as limits
import repository_metadata
import native_metadata as s
from native_metadata import HEADER, MAX_STORAGE_BYTES, read_record, val


def guid(value):
    result = str(uuid.UUID(value))
    if result == s.ZERO:
        raise ValueError('Zero UUID is forbidden')
    return result


def context_objects(encoded):
    return dict(iter_context_objects(encoded))


def context_bytes(value, error='Oversized or invalid context'):
    """Local file handoffs carry bytes, while older requests carry base64."""
    if isinstance(value,bytes):
        if len(value)>limits.get('storage_bytes',MAX_STORAGE_BYTES):raise ValueError(error)
        return value
    return s.decode_storage(value,error)


def read_context_file(path, artifact, *, budget=None):
    """Bind a local fixed-path file to the bridge's verified byte count and hash."""
    budget=limits.get('storage_bytes',MAX_STORAGE_BYTES) if budget is None else budget
    path=Path(path)
    if not isinstance(artifact,dict) or set(artifact)!={'bytes','sha256'}:
        raise ValueError('Missing context file proof')
    size=artifact['bytes'];digest=artifact['sha256']
    if type(size) is not int or not 128<=size<=budget or path.is_symlink() or not path.is_file() or path.stat().st_size!=size:
        raise ValueError('Missing, incomplete or oversized context file')
    with path.open('rb') as source:
        data=source.read(size+1)
    if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError('Context file differs from the bridge proof')
    return data


def iter_context_objects(encoded):
    """Validate the container; yield checked object documents one at a time."""
    data = context_bytes(encoded)
    s.validate_storage(data)
    pos, seen = 12, set()
    while pos < len(data):
        raw, pos = s.read_record(data, pos)
        if not raw.startswith(repository_metadata.HEADER_PREFIXES):
            break
        docs = repository_metadata.documents(raw)
        m = docs[0]
        oid = guid(s.val(m[1]))
        if oid in seen:
            raise ValueError('Duplicate context UUID')
        seen.add(oid)
        yield oid,docs


def delta_objects(storage):
    """Read the exact descriptor-only manifest returned by updateInfo."""
    manifest = storage.manifest
    if len(manifest)<2 or val(manifest[0])!='0' or not val(manifest[1]).isdecimal():
        raise ValueError('Invalid updateInfo delta manifest')
    count = int(val(manifest[1]))
    if len(manifest)!=2+4*count or len(storage)!=count+1:
        raise ValueError('Unexpected updateInfo delta records')
    objects = {}
    for pos in range(2,len(manifest),4):
        oid, metadata, body, streams = map(val, manifest[pos:pos+4])
        oid = guid(oid)
        if oid in objects or metadata not in storage or body!='0'*40 or streams!='0':
            raise ValueError('Invalid updateInfo descriptor entry')
        objects[oid] = repository_metadata.documents(storage[metadata], oid)
    return objects


def children(metadata):
    result = []
    group = metadata[12]
    if int(s.val(group[0])) != len(group)-1:
        raise ValueError('Invalid child class map')
    for row in group[1:]:
        if int(s.val(row[1])) != len(row)-2:
            raise ValueError('Invalid child class count')
        result.extend((guid(s.val(oid)), s.val(row[0])) for oid in row[2:])
    if len({oid for oid, _ in result}) != len(result):
        raise ValueError('Duplicate child UUID')
    return result


def children_row(groups):
    rows=[[s.atom(cls),s.atom(len(ids)),*[s.atom(oid) for oid in ids]] for cls,ids in groups.items() if ids]
    return [s.atom(len(rows)),*rows]

def child_groups(metadata):
    """Return the ordered UUIDs in each nonempty repository descriptor group."""
    if len({val(row[0]) for row in metadata[12][1:]})!=len(metadata[12])-1:
        raise ValueError('Duplicate child class in metadata')
    groups={}
    for oid,cls in children(metadata):groups.setdefault(cls,[]).append(oid)
    return groups


def permutation_slots(before,after):
    if len(before)!=len(after) or set(before)!=set(after):return None
    return {index for index,(old,new) in enumerate(zip(before,after)) if old!=new}


def stable_slots(before,after):
    return {index for index,(old,new) in enumerate(zip(before,after)) if old==new}


def reconcile_children(metadata,before,after,*,allow_missing=False):
    """Project changed native groups and keep independent descriptor order elsewhere."""
    groups=child_groups(metadata)
    for cls in dict.fromkeys((*before,*after)):
        old=list(before.get(cls,()))
        final=list(after.get(cls,()))
        if allow_missing and cls not in groups and old:
            if final:groups[cls]=final
            continue
        if set(groups.get(cls,()))!=set(old):raise ValueError('Source child descriptor differs from native membership')
        if old==final:continue
        slots=permutation_slots(old,final)
        if slots:
            moves={old[index]:final[index] for index in slots}
            final=[moves.get(oid,oid) for oid in groups[cls]]
        elif slots is None and old and final:
            stable=stable_slots(old,final)
            descriptor=groups[cls]
            if all(descriptor[index]==oid for index,oid in enumerate(old) if index not in stable):
                final=[descriptor[index] if index in stable else oid for index,oid in enumerate(final)]
        if final:groups[cls]=final
        else:groups.pop(cls,None)
    return children_row(groups)


def child_group_proof(metadata,native_groups,*,addressed=False):
    groups=child_groups(metadata)
    native={cls:list(values) for cls,values in native_groups.items() if values}
    partial={cls:set(values) for cls,values in groups.items()}!={cls:set(values) for cls,values in native.items()}
    if partial and (not addressed or any(set(values)-set(native.get(cls,())) for cls,values in groups.items())):
        raise ValueError('Child descriptor differs from native membership')
    proof=dict(children=groups)
    if groups!=native:proof['native_children']=native
    if partial:proof['partial_children']=True
    return proof


def verify_collection_positions(before,after,objects,*,descriptor,root):
    """Prove header positions for changed collections with retained bound objects."""
    stable=stable_slots(before,after)
    if len(stable)==len(after):return
    error='Relocating metadata with a bound repository owner requires matching source header positions'
    positions=[int(val(objects[oid][0][10])) for oid in before]
    current=dict(zip(before,positions))
    written={index for index,oid in enumerate(after) if index not in stable and current.get(oid)!=index}
    if any(positions[index] in written for index in stable):raise ValueError(error)
    retained=set(after)
    moved=[index for index,oid in enumerate(before) if index not in stable and oid in retained]
    if not any(val(objects[before[index]][0][4])==root for index in moved):return
    if all(position==index for index,position in enumerate(positions)):return
    if (any(positions[index]!=index for index in moved) or descriptor is None
            or len(descriptor)!=len(before) or set(descriptor)!=set(before)
            or any(descriptor[index]!=oid for index,oid in enumerate(before) if index not in stable)):
        raise ValueError(error)


def context_metadata(data, object_id):
    if data[:8] != HEADER[:8] or len(data) > limits.get('storage_bytes',MAX_STORAGE_BYTES):
        raise ValueError("Unsupported updateInfo context")
    pos, found = 12, []
    while pos < len(data):
        raw, pos = read_record(data, pos)
        if not raw.startswith(repository_metadata.HEADER_PREFIXES):
            break
        docs = repository_metadata.documents(raw)
        if val(docs[0][1]).lower() == object_id.lower():
            found.append(docs)
    if len(found) != 1:
        raise ValueError("Object missing or duplicated in updateInfo context")
    return found[0]
