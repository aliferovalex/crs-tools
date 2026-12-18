"""Read design-time reference names and UUID pairs from native values and forms."""
import re
import uuid

from crs_tools.formats import native_metadata as s
from crs_tools.metadata import metadata_identifiers as ids, native_predefined_reader


GUID=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',re.IGNORECASE)


def reference_name(reference):
    """Return (kind, owner name, value kind, item name) for a named value."""
    if reference == '':return None, None, 'empty', None
    parts = reference.split('.')
    if len(parts) not in (3, 4) or any(not re.fullmatch(r'[^\W\d]\w{0,79}', p, re.UNICODE) for p in parts):
        raise ValueError('Unsupported design-time reference: ' + reference)
    kind, name = parts[:2]
    if len(parts) == 4 and kind == 'Enum' and parts[2] == 'EnumValue':return kind, name, 'enum', parts[3]
    if len(parts) == 3 and parts[2] == 'EmptyRef':
        ids.class_id(kind)
        return kind, name, 'empty', None
    if len(parts) == 3 and kind in native_predefined_reader.FAMILIES:return kind, name, 'predefined', parts[2]
    raise ValueError('Unsupported design-time reference: ' + reference)


def native_value_pair(node):
    """Recognize a native design-time reference pair without reading quoted strings."""
    if (len(node)==3 and all(isinstance(item,s.Atom) and not item.quoted for item in node)
            and s.val(node[0])=='0'):
        kind,value=(s.val(item).lower() for item in node[1:])
        if GUID.fullmatch(kind) and GUID.fullmatch(value):return kind,value
    return None


def form_choice_pair(node, choice_type):
    if not (len(node)==3 and isinstance(node[0],s.Atom) and s.val(node[0])=='#'
            and isinstance(node[1],s.Atom) and not node[1].quoted and s.val(node[1])==choice_type):
        return None
    value=node[2]
    if (not isinstance(value,list) or (len(value),s.val(value[0]) if value and isinstance(value[0],s.Atom) else None) not in ((6,'0'),(7,'1'))
            or value[0].quoted or not isinstance(value[1],s.Atom) or value[1].quoted or s.val(value[1]) not in ('0','1')):
        raise ValueError('Unsupported native form choice value')
    if s.val(value[1])!='0':return None
    if (not isinstance(value[2],list) or len(value[2])!=1 or not isinstance(value[2][0],s.Atom) or s.val(value[2][0])!='U'
            or any(not isinstance(item,s.Atom) or item.quoted for item in value[3:5])):
        raise ValueError('Invalid native form choice reference')
    return tuple(str(uuid.UUID(s.val(item))) for item in value[3:5])


def native_value_sites(documents,*,form=False):
    choice_type=ids.value_type_id('FormChoiceValue') if form else None
    pending=[documents]
    while pending:
        node=pending.pop()
        if not isinstance(node,list):continue
        pair=native_value_pair(node)
        if pair is not None and s.ZERO not in pair:
            yield pair,node[2]
        elif choice_type is not None:
            pair=form_choice_pair(node,choice_type)
            if pair is not None and s.ZERO not in pair:
                yield pair,node[2][4]
        pending.extend(node)


def native_value_pairs(documents,*,form=False):
    return (pair for pair,_ in native_value_sites(documents,form=form))


def form_value_pairs(raw):
    from crs_tools.metadata.forms import native_form_reader

    return native_value_pairs(native_form_reader.bundle(raw),form=True)
