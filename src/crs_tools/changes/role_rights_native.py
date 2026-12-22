"""Native role states and opaque complete restriction matrices.

Extended tables carry a version before the state count and a restriction map
after the states. Restriction contents remain intact; this is not a Rights.xml
compiler and does not infer XML names from their native ordering.
"""
import copy
from collections import Counter
from dataclasses import dataclass
import uuid
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits as limits


@dataclass(frozen=True)
class Table:
    states: tuple
    restrictions: tuple = ()
    extended: bool = False


def count(node):
    value = s.val(node)
    if not value.isascii() or not value.isdigit() or int(value) > 1000000:
        raise ValueError('Invalid native rights count')
    return int(value)


def guid(node):
    value = s.val(node)
    if str(uuid.UUID(value)) != value:
        raise ValueError('Invalid native right UUID')
    return value


def read(node, *, copy_restrictions=True, allow_inherited=False):
    if not isinstance(node, list) or not node:
        raise ValueError('Invalid native rights table')
    version = count(node[0])
    if version == 0:
        if len(node) % 2 != 1:
            raise ValueError('Invalid native rights pair count')
        start, end, extended = 1, len(node), False
    else:
        if version != 1 or len(node) < 3:
            raise ValueError('Unsupported native rights table version')
        n = count(node[1]); start, end, extended = 2, 2 + n * 2, True
        if end >= len(node):
            raise ValueError('Truncated extended native rights table')
    states = []; seen = set()
    allowed_states = ('1', '-1', '2') if allow_inherited else ('1', '-1')
    for i in range(start, end, 2):
        oid, value = guid(node[i]), s.val(node[i + 1])
        if oid in seen or value not in allowed_states:
            raise ValueError('Duplicate native right or unsupported state')
        seen.add(oid); states.append((oid, int(value)))
    restrictions = []
    if extended:
        size = count(node[end])
        if len(node) != end + 1 + size:
            raise ValueError('Invalid native restriction map count')
        seen = set()
        for item in node[end + 1:]:
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError('Invalid native restriction entry')
            oid, matrix = guid(item[0]), item[1]
            if oid in seen or not isinstance(matrix, list) or not matrix:
                raise ValueError('Duplicate or invalid native restriction entry')
            if len(matrix) != 1 + count(matrix[0]) or any(not isinstance(row, list) for row in matrix[1:]):
                raise ValueError('Invalid native restriction matrix count')
            seen.add(oid)
            restrictions.append((oid,copy.deepcopy(matrix) if copy_restrictions else matrix))
    return Table(tuple(states), tuple(restrictions), extended)


def _file_rows(docs):
    if len(docs)!=1 or not isinstance(docs[0],list) or len(docs[0])!=7 or s.val(docs[0][0])!='10':
        raise ValueError('Unsupported native role file')
    rows=docs[0][1]
    if not isinstance(rows,list) or not rows or len(rows)!=count(rows[0])+1:
        raise ValueError('Invalid native role object count')
    return rows


def _object_owner(row):
    if not isinstance(row,list) or len(row)!=2:
        raise ValueError('Invalid native role object')
    header=row[0]
    if (not isinstance(header,list) or len(header) not in (4,5) or s.val(header[0])!='1'
            or s.val(header[2])!=('0' if len(header)==4 else '1')):
        raise ValueError('Unsupported native role reference')
    owner=guid(header[1])
    if owner==s.ZERO:
        raise ValueError('Zero native role reference')
    return owner


def direct_grants(raw):
    """Count visible grants only for explicit, unrestricted object rights."""
    docs = s.Parser(raw.decode('utf-8-sig')).documents()
    rows = _file_rows(docs)
    if [s.render(x) for x in docs[0][2:]] != ['{0}', '4294967295', '1', '0', '4294967295']:
        return None
    result = {}
    for row in rows[1:]:
        owner = _object_owner(row)
        if owner in result or s.render(row[0]) != '{1,' + owner + ',0,0}':
            return None
        table = read(row[1])
        if table.extended:
            return None
        result[owner] = sum(value == 1 for _, value in table.states)
        if not result[owner]:
            return None
    return result or None


def _adopted_file(document):
    marker = document[4]
    return isinstance(marker, s.Atom) and not marker.quoted and s.val(marker) == '2'


def verify_adopted_change(before, after):
    """Keep rights that the readable XML omits distinct from inherited rights."""
    def hidden_states(raw):
        if raw is None:
            return Counter()
        docs = s.Parser(raw.decode('utf-8-sig')).documents()
        rows = _file_rows(docs)
        if not _adopted_file(docs[0]):
            raise ValueError('Expected native rights of a borrowed role')
        states = Counter()
        for row in rows[1:]:
            _object_owner(row)
            table = read(row[1], copy_restrictions=False, allow_inherited=True)
            states.update((s.render(row[0]), right) for right, value in table.states if value == -1)
        return states

    if hidden_states(before) != hidden_states(after):
        raise ValueError('Cannot change a native right hidden by the adopted role XML export')


def visible_condition_matrix(matrix):
    """Recognize matrices with readable conditions and at most one default row."""
    readable=False
    for index,row in enumerate(matrix[1:]):
        if len(row)<3 or s.render(row[0])!='1' or not isinstance(row[1],s.Atom) or not row[1].quoted:
            return False
        if row[1].value.strip():
            readable=True
        elif index!=0 or s.render(row)!='{1,"",0}':
            return False
    return readable


def compiled_restrictions(prior,target):
    """Take complete compiled restrictions only for recognizable allowed rights."""
    old_matrices,new_matrices=dict(prior.restrictions),dict(target.restrictions)
    old_states,new_states=dict(prior.states),dict(target.states)
    matrices={}
    for right in dict.fromkeys((*old_matrices,*new_matrices)):
        previous,current=old_matrices.get(right),new_matrices.get(right)
        if previous is not None and current is not None and s.render(previous)==s.render(current):
            matrices[right]=previous
            continue
        if (previous is not None and (old_states.get(right)!=1 or not visible_condition_matrix(previous))
                or current is not None and (new_states.get(right)!=1 or not visible_condition_matrix(current))):
            raise ValueError('Compiled rights changed an unverified adopted role restriction')
        if current is not None:
            matrices[right]=current
    return matrices


def restore_adopted_states(before, compiled):
    """Apply compiler-visible right states inside the verified borrowed table."""
    from crs_tools.formats.native_metadata import splice

    text=before.decode('utf-8-sig')
    old_docs=s.Parser(text).documents()
    new_docs=s.Parser(compiled.decode('utf-8-sig')).documents()
    old_rows,new_rows=(_file_rows(docs) for docs in (old_docs,new_docs))
    old,new=old_docs[0],new_docs[0]
    if _adopted_file(new):
        return None
    if (not _adopted_file(old) or s.render(new[4])!='4294967295'
            or s.render(old[2:4]+old[5:])!=s.render(new[2:4]+new[5:])):
        raise ValueError('Compiled rights differ from the verified adopted role envelope')
    for row in (*old_rows[1:],*new_rows[1:]):
        _object_owner(row)
    original={s.render(row[0]):row[1] for row in old_rows[1:]}
    current={s.render(row[0]):row[1] for row in new_rows[1:]}
    if len(original)!=len(old_rows)-1 or len(current)!=len(new_rows)-1 or original.keys()!=current.keys():
        raise ValueError('Compiled rights changed the verified adopted role selectors')
    edits=[]
    for selector,table in original.items():
        prior=read(table,copy_restrictions=False,allow_inherited=True)
        target=read(current[selector],copy_restrictions=False)
        states=dict(target.states)
        if states.keys()-{right for right,_ in prior.states}:
            raise ValueError('Compiled rights introduced a right outside the verified adopted table')
        start=2 if prior.extended else 1
        state_atoms=[]
        state_edits=[]
        for index,(right,value) in enumerate(prior.states):
            identity,atom=table[start+index*2:start+index*2+2]
            changed=states.get(right,-1 if value==-1 else 2)
            if (value==-1)!=(changed==-1):
                raise ValueError('Cannot change a native right hidden by the adopted role XML export')
            if value!=changed:
                if s.render(atom)!=str(value):
                    raise ValueError('Invalid native adopted right state')
                state_edits.append((atom.start,atom.end,str(changed)))
            state_atoms.extend((identity,atom if value==changed else s.atom(changed)))
        matrices=compiled_restrictions(prior,target)
        if dict(prior.restrictions)==matrices:
            edits.extend(state_edits)
        else:
            layout=([s.atom(1),s.atom(len(prior.states)),*state_atoms,s.atom(len(matrices)),
                     *([s.atom(right),matrix] for right,matrix in matrices.items())] if matrices else
                    [s.atom(0),*state_atoms])
            edits.append((table.start,table.end,s.render_native_text(layout)))
    result=splice(before,text,edits)
    file_references(result,expected_adopted=True)
    verify_adopted_change(before,result)
    return result


def order_file_objects(docs):
    """Normalize order across UUIDs. Same-UUID rows and their values stay intact."""
    try:
        rows=_file_rows(docs)
        if docs[0][0].quoted:return docs
        ordered=sorted(rows[1:],key=_object_owner)
    except ValueError:
        return docs
    return [[docs[0][0],[rows[0],*ordered],*docs[0][2:]]]


def reference_atoms(docs, *, expected_adopted=None):
    """Actual object and ordinary RLS field UUID slots in a complete role stream.

    Right UUIDs, negative standard codes and standard-attribute class markers
    are not metadata UUID references. Standard fields depend on their owner.
    Unknown field selectors must be mapped before they can participate in a
    destructive dependency check.
    """
    rows = _file_rows(docs)
    inherited = _adopted_file(docs[0])
    if expected_adopted is not None and inherited != expected_adopted:
        raise ValueError('Native rights stream differs from the declared role belonging')
    for row in rows[1:]:
        _object_owner(row)
        yield row[0][1]
        for _, matrix in read(row[1],copy_restrictions=False,allow_inherited=inherited).restrictions:
            for condition in matrix[1:]:
                if len(condition) < 3 or len(condition) != 3 + count(condition[2]):
                    raise ValueError('Invalid native restriction fields')
                for path in condition[3:]:
                    if (not isinstance(path, list) or len(path) != 2 or not isinstance(path[0], list)
                            or len(path[0]) not in (1, 2) or s.val(path[0][0]) != '0' or not isinstance(path[1], list)):
                        raise ValueError('Unsupported native role restriction field selector')
                    if len(path[0]) == 2:
                        table_id = guid(path[0][1])
                        if table_id == s.ZERO:
                            raise ValueError('Zero native role table reference')
                        yield path[0][1]
                    if len(path[1]) == 1:
                        if len(path[0]) > 1:
                            raise ValueError('Unsupported native standard tabular restriction field')
                        code = s.val(path[1][0])
                        if len(code) > 11 or not code.startswith('-') or not code[1:].isascii() or not code[1:].isdigit() or not -2147483648 <= int(code) < 0 or str(int(code)) != code:
                            raise ValueError('Invalid native standard restriction field code')
                        # A standard field has no metadata UUID of its own. The
                        # owner is already included by the object header.
                        continue
                    if len(path[1]) != 2 or s.val(path[1][0]) != '0':
                        raise ValueError('Unsupported native role restriction field selector')
                    field = guid(path[1][1])
                    if field == s.ZERO:
                        raise ValueError('Zero native role field reference')
                    yield path[1][1]


def file_references(raw, *, expected_adopted=None):
    if not isinstance(raw,bytes) or len(raw)>limits.get('record_bytes'):
        raise ValueError('Invalid native role file')
    docs = s.Parser(raw.decode('utf-8-sig')).documents()
    return frozenset(s.val(atom) for atom in reference_atoms(docs, expected_adopted=expected_adopted))
