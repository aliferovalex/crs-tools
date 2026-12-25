"""Prove small historical XML edits against complete native record pairs."""
from base64 import b64decode
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.changes import form_conditional_appearance as rules, xml_compare, xml_metadata_references
from crs_tools.exports.export_coverage import declaration_node
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import native_identity, native_tabular


def _replace(raw, root, changes):
    """Preserve the exact platform spelling outside simple scalar nodes."""
    spans = xml_compare.element_spans(raw, root, changes)
    edits = []
    for node, value in changes.items():
        start, stop = spans[node]
        fragment = raw[start:stop]
        tag = xml_compare.XML_TAG_NAME.match(fragment)[0][1:]
        opening = xml_compare.XML_START_TAG.match(fragment)[0]
        if len(node) or value != value.strip() or any(c in value for c in '\r\n\t'):
            raise ValueError('Unsupported scalar layout')
        def render(text):
            prefix = opening[:-2]+b'>' if opening.endswith(b'/>') else opening
            if not text:
                return prefix[:-1]+b'/>'
            return prefix+escape(text).encode()+b'</'+tag+b'>'
        if render(node.text) != fragment:
            raise ValueError('Unverified scalar spelling')
        edits.append((start, stop, render(value)))
    result = xml_metadata_references.apply_edits(raw, edits)
    ET.fromstring(result)
    return result


def _attributes(raw, record):
    docs = native.Parser(raw.decode('utf-8-sig')).documents()
    native_identity.common_identity(docs, record['id'], record['name'])
    def walk(node):
        if isinstance(node, list):
            uid = native_identity.common_identity_uuid(node)
            if uid:
                yield uid, node
            for child in node:
                yield from walk(child)
    return list(walk(docs)), docs[0]


def declaration(before, after, xml, record):
    """No registration changes are allowed, even when the end tree differs."""
    root = ET.fromstring(xml)
    owner = declaration_node(root, record['id'], record['kind'], record['name'])
    if before == after:
        return xml
    left, body = _attributes(before, record)
    right, _ = _attributes(after, record)
    if [k for k,_ in left] != [k for k,_ in right] or len(dict(left)) != len(left):
        raise ValueError('Changed or ambiguous child registration')
    [(uid, old, new)] = [(k,a,b) for (k,a),(_,b) in zip(left,right) if native.render(a)!=native.render(b)]
    uid = native_identity.identifier(uid)
    sections = []
    if record['kind'] in native_tabular.kinds():
        for entry in native_tabular.collection(body,record['kind']):
            section, *fields = native_tabular.feature_ids(entry)
            if uid in fields:
                sections.append(section)
    if sections:
        [section] = sections
        [owner] = owner.findall(MD+'ChildObjects/'+MD+'TabularSection[@uuid="'+section+'"]')
    [attr] = owner.findall(MD+'ChildObjects/'+MD+'Attribute[@uuid="'+uid+'"]')
    if sum(node.get('uuid')==uid for node in root.iter())!=1:
        raise ValueError('Ambiguous attribute UUID')
    [props] = attr.findall(MD+'Properties')
    core = '{'+xml_namespaces.CORE+'}'
    [item] = props.findall(MD+'Synonym/'+core+'item')
    [language] = item.findall(core+'lang')
    [content] = item.findall(core+'content')
    [comment] = props.findall(MD+'Comment')
    for row in (old,new):
        if (len(row)!=9 or native.val(row[0])!='3' or not isinstance(row[3],list)
                or len(row[3])!=3 or native.val(row[3][0])!='1'
                or not all(isinstance(v,native.Atom) and v.quoted for v in (row[2],*row[3][1:],row[4]))
                or native.val(row[2])!=props.findtext(MD+'Name')
                or native.val(row[3][1])!=language.text):
            raise ValueError('Unverified attribute text layout')
    scalar, edits = {}, []
    for node, a, b in ((content,old[3][2],new[3][2]), (comment,old[4],new[4])):
        if (node.text or '')!=native.val(a) or node.attrib:
            raise ValueError('Attribute differs from previous XML')
        if a.value!=b.value:
            scalar[node]=b.value
            edits.append((a.start,a.end,native.render(b)))
    if not new[3][2].value or native.splice(before,before.decode('utf-8-sig'),edits)!=after:
        raise ValueError('Other native declaration changes')
    return _replace(xml,root,scalar)


def _settings(raw):
    body = rules.forms.bundle(raw)
    entries = rules.forms.attribute_entries(body)
    settings = rules.storage(body[3], len(entries))
    if not settings or settings[3] is None:
        raise ValueError('No conditional appearance')
    block, root, scopes, section = settings
    token = block[-1]
    encoded = native.render(token)[len(rules.BASE64_MARKER):-1]
    return token, b64decode(''.join(encoded.split()),validate=True), root, scopes, section, rules.binding_paths(block)


def _comparison(rule, scopes, bindings):
    [group] = rule.findall(rules.SETTINGS+'filter')
    comparisons = rules.filter_comparisons(group, scopes)
    if (not comparisons or len(comparisons)!=1 or len(group)!=1 or len(group[0])!=3
            or comparisons[0][0] not in bindings or comparisons[0][2]!=rules.TEXT):
        raise ValueError('Unsupported conditional comparison')
    return group[0][1],group[0][2]


def form(before, after, xml):
    """Only one bound string comparison may differ. Unknown rules stay opaque."""
    a, raw, root, scopes, old, bindings = _settings(before)
    b, target, _, other_scopes, new, _ = _settings(after)
    edit = (a.start,a.end,after.decode('utf-8-sig')[b.start:b.end])
    if native.splice(before,before.decode('utf-8-sig'),[edit])!=after or len(old)!=len(new):
        raise ValueError('Other form changes')
    # Locate one candidate, then prove the entire settings record by substitution.
    [index] = [i for i,(l,r) in enumerate(zip(old,new)) if ET.tostring(l)!=ET.tostring(r)]
    original = _comparison(old[index],scopes,bindings)
    updated = _comparison(new[index],other_scopes,bindings)
    edits = {l:r.text for l,r in zip(original,updated) if l.text!=r.text}
    if not edits or not all(edits.values()) or _replace(raw,root,edits)!=target:
        raise ValueError('Unexplained conditional settings changes')
    document, ns = xml_namespaces.parse(xml.decode('utf-8-sig'))
    [section] = document.findall(rules.forms.Q+'Attributes/'+rules.APPEARANCE)
    if (document.tag!=rules.forms.Q+'Form' or len(section)!=len(old)
            or xml_compare.canonical(section[index],ns)!=xml_compare.canonical(old[index],scopes)):
        raise ValueError('Conditional rule differs from verified XML')
    nodes = _comparison(section[index],ns,bindings)
    changes = {node:edits[src] for node,src in zip(nodes,original) if src in edits}
    return _replace(xml,document,changes)
