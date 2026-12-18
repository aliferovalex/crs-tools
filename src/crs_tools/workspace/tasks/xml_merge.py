"""Merge properties of stable 1C declarations and managed forms without rewriting XML."""
from dataclasses import dataclass
import re
from uuid import UUID
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

from crs_tools.workspace.tasks import form_tree as agent_form_tree
from crs_tools.changes.xml_compare import FORM, Q, element_spans, known_version


# A rename or change of extension binding needs checks beyond one file.
IDENTITY = {Q + name for name in ('Name', 'ObjectBelonging', 'ExtendedConfigurationObject')}


@dataclass(frozen=True)
class Declaration:
    gaps: tuple
    values: dict

    def render(self):
        parts = [self.gaps[0]]
        for value, gap in zip(self.values.values(), self.gaps[1:]):
            parts.extend((value, gap))
        return b''.join(parts)


def _properties(owner, seen):
    """Descend only through ChildObjects, never through an XML property value."""
    uid = UUID(owner.get('uuid', ''))
    if not uid.int or uid in seen or not owner.tag.startswith(Q):
        raise ValueError('Missing or ambiguous object identity')
    seen.add(uid)
    blocks = owner.findall(Q + 'Properties')
    children = owner.findall(Q + 'ChildObjects')
    if len(blocks) != 1 or len(children) > 1:
        raise ValueError('Ambiguous declaration layout')
    names = set()
    for prop in blocks[0]:
        if not prop.tag.startswith(Q) or prop.tag in names:
            raise ValueError('Unknown or duplicate property')
        names.add(prop.tag)
        if prop.tag not in IDENTITY:
            yield prop, (uid, prop.tag)
    if children:
        for child in children[0]:
            if child.get('uuid') and child.find(Q + 'Properties') is not None:
                yield from _properties(child, seen)


FORM_COLLECTIONS = {FORM + n for n in ('ChildItems', 'Attributes', 'Commands', 'Parameters',
                                       'Columns', 'AdditionalColumns')}
FORM_FIXED = {FORM + n for n in ('BaseForm', 'CommandInterface', 'CommandSet', 'ConditionalAppearance')}


def _form_properties(root):
    """Use the active owner path. Inherited controls can repeat every live ID."""
    if root.tag != FORM + 'Form' or not known_version(root):
        raise ValueError('Expected a supported managed form')

    def visit(owner, scope):
        names, ids, fields = set(), set(), set()
        for child in owner:
            tag = child.tag
            if not tag.startswith(FORM) or tag in FORM_FIXED:
                continue
            if tag in FORM_COLLECTIONS:
                key = (tag, child.get('table'))
                if key in fields:
                    raise ValueError('Duplicate form collection')
                fields.add(key)
                yield from visit(child, scope + (key,))
            elif tag == FORM + 'Events':
                if tag in fields:
                    raise ValueError('Duplicate event collection')
                fields.add(tag)
                events = set()
                for event in child:
                    identity = (event.get('name'), event.get('callType'))
                    if event.tag != FORM + 'Event' or not identity[0] or identity in events or len(event):
                        raise ValueError('Ambiguous managed form event')
                    events.add(identity)
                    yield event, (scope, tag, identity)
            elif tag == FORM + 'Action' and owner.tag == FORM + 'Command':
                key = (scope, tag, child.get('callType'))
                if key in fields or len(child):
                    raise ValueError('Ambiguous managed form command action')
                fields.add(key)
                yield child, key
            elif 'id' in child.attrib or 'name' in child.attrib or owner.tag in FORM_COLLECTIONS:
                name, number = child.get('name', '').casefold(), child.get('id')
                parameter = owner.tag == FORM + 'Parameters' and tag == FORM + 'Parameter'
                if not name or name in names or (not parameter and (not number or number in ids)):
                    raise ValueError('Missing or ambiguous managed form identity')
                names.add(name)
                if number is not None:
                    ids.add(number)
                yield from visit(child, scope + ((tag, number, name),))
            else:
                if tag in fields:
                    raise ValueError('Duplicate managed form property')
                fields.add(tag)
                # Unknown wrappers containing identified items must stay byte-stable.
                if not any('id' in item.attrib or item.tag in FORM_COLLECTIONS for item in child.iter()):
                    yield child, (scope, tag)

    yield from visit(root, ())


def _parse(raw, *, form=False):
    raw.decode('utf-8-sig')
    if b'\0' in raw or b'<!DOCTYPE' in raw:
        raise ValueError('Unsafe XML declaration')
    declaration = re.match(rb'(?:\xef\xbb\xbf)?<\?xml\s+([^?]*)\?>', raw)
    if declaration:
        encoding = re.search(rb"""encoding\s*=\s*['"]([^'"]+)['"]""", declaration[1])
        if encoding and encoding[1].lower() != b'utf-8':
            raise ValueError('Expected UTF-8 XML')
    try:
        root = ET.fromstring(raw)
        if form:
            keys = dict(_form_properties(root))
        elif root.tag == Q + 'MetaDataObject' and len(root) == 1:
            keys = dict(_properties(root[0], set()))
        else:
            raise ValueError('Expected one metadata declaration')
        spans = element_spans(raw, root, keys)
    except (ET.ParseError, ExpatError, LookupError, RecursionError) as exc:
        raise ValueError('Invalid metadata XML') from exc
    if (not keys and not form) or len(spans) != len(keys):
        raise ValueError('Incomplete property ranges')
    gaps, values, cursor = [], {}, 0
    for node, (start, end) in spans.items():
        if not cursor <= start < end <= len(raw):
            raise ValueError('Invalid property range')
        gaps.append(raw[cursor:start])
        values[keys[node]] = raw[start:end]
        cursor = end
    gaps.append(raw[cursor:])
    return Declaration(tuple(gaps), values)


def _choose(base, local, incoming):
    if local == base:
        return incoming
    if incoming == base or incoming == local:
        return local
    raise ValueError('Competing XML property edits')


def _layout(doc, common):
    """Only omitted simple form values may vary between stable property anchors."""
    gaps, structure, segment, fixed = [], [], [], []
    for gap, (key, value) in zip(doc.gaps, doc.values.items()):
        segment.append(gap)
        if key in common:
            fixed.append(gap)
            structure.append(b''.join(fixed))
            gaps.append(b''.join(segment))
            segment, fixed = [], []
        else:
            if len(key) != 2 or not re.fullmatch(rb'<([^\s<>/]+)>[^<]+</\1>', value):
                raise ValueError('Only simple form properties may appear or disappear')
            segment.append(value)
            fixed.append(gap.rstrip(b' \t\r\n'))
    gaps.append(b''.join(segment) + doc.gaps[-1])
    structure.append(b''.join(fixed) + doc.gaps[-1])
    return tuple(gaps), tuple(structure)


def merge_properties(base, local, incoming, *, form=False):
    """Merge atomic XML properties, retaining the exact owner structure and spelling."""
    source = _parse(base, form=form)
    left = source if local == base else _parse(local, form=form)
    right = source if incoming == base else _parse(incoming, form=form)
    try:
        return _combine(source, left, right, form)
    except ValueError:
        if not form:
            raise
        return agent_form_tree.reconcile((base, local, incoming), _choose, _merge_aligned)


def _merge_aligned(base, local, incoming, *, form):
    return _combine(*(_parse(raw, form=form) for raw in (base, local, incoming)), form)


def _combine(source, left, right, form):
    docs = (source, left, right)
    common = source.values.keys() & left.values.keys() & right.values.keys()
    order = [key for key in source.values if key in common]
    if any([k for k in d.values if k in common] != order for d in (left, right)):
        raise ValueError('XML property order changed')
    if all(d.gaps == source.gaps and d.values.keys() == common for d in docs):
        gaps = source.gaps
    elif form:
        layouts, frames = zip(*(_layout(d, common) for d in docs))
        if frames[0] != frames[1] or frames[0] != frames[2]:
            raise ValueError('Managed form structure changed')
        gaps = tuple(_choose(*parts) for parts in zip(*layouts))
    else:
        raise ValueError('Metadata identity, layout or structure changed')
    result = {}
    for key in source.values.keys() | left.values.keys() | right.values.keys():
        value = _choose(*(doc.values.get(key) for doc in docs))
        if value is not None:
            result[key] = value
    merged = Declaration(gaps, {key: result[key] for key in order}).render()
    verified = _parse(merged, form=form)
    if verified.values != result:
        raise ValueError('Merged XML failed verification')
    return merged
