"""Read the common identity prefix and the registration target of native metadata."""
from uuid import UUID

from crs_tools.formats import native_metadata as s


def common_identity_uuid(row):
    """Recognize the common property identity prefix in measured revisions."""
    if not isinstance(row,list) or len(row)<3 or not isinstance(row[0],s.Atom):return None
    identity=row[1]
    if not isinstance(identity,list) or len(identity)!=3 or not all(isinstance(value,s.Atom) for value in identity):
        return None
    revision=s.val(row[0]);marker=s.val(identity[0])
    if revision=='3' and marker=='1':
        return s.val(identity[2])
    if (revision,marker,len(row)) in (('1','0',9),('2','1',10)):
        # Exactly one counted registration, followed by the revision-2 target if present.
        if (not isinstance(row[2],s.Atom) or not row[2].quoted or not row[2].value
                or any(not isinstance(a,s.Atom) or a.quoted for a in (row[0],*identity,*row[5:]))
                or s.val(identity[1])!='0' or s.val(row[5])!='0' or s.val(row[6])!='1'
                or s.val(row[8])!='3' or revision=='2' and s.val(row[9])!=s.ZERO):
            return None
        try:
            if any(identifier(a.value)!=a.value.lower() for a in (identity[2],row[7])):
                return None
        except ValueError:
            return None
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


def identifier(value):
    value=str(UUID(value))
    if value==s.ZERO:raise ValueError('Zero declared metadata identity')
    return value


def atoms(node):
    result=set()
    def visit(value):
        if isinstance(value,list):
            for item in value:visit(item)
        elif not value.quoted:
            try:result.add(str(UUID(s.val(value))))
            except ValueError:pass
    visit(node);return result


def common_identity(body,oid,name=None):
    matches=[]
    def visit(node):
        if not isinstance(node,list):return
        if common_identity_uuid(node)==oid:
            if not isinstance(node[2],s.Atom) or not node[2].quoted or name is not None and s.val(node[2])!=name:raise ValueError('Compiled common metadata name differs from XML')
            matches.append(node)
        for child in node:visit(child)
    visit(body)
    if len(matches)!=1:raise ValueError('Missing or ambiguous compiled common identity: '+oid)
    return matches[0]
