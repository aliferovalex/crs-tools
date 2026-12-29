"""Prove small XML edits against complete native record pairs."""
from base64 import b64decode
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.changes import form_conditional_appearance as rules, xml_compare, xml_metadata_references
from crs_tools.changes import form_layout_properties as layout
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


def _translations(common):
    if (len(common) != 9 or native.render(common[0]) != '3'
            or not isinstance(common[3], list) or not common[3]):
        raise ValueError('Unsupported native text properties')
    count, *pairs = common[3]
    if (len(pairs) % 2 or native.render(count) != str(len(pairs) // 2)
            or not all(isinstance(v, native.Atom) and v.quoted for v in (common[2], *pairs, common[4]))):
        raise ValueError('Invalid native translation layout')
    values = {lang.value: text for lang, text in zip(pairs[::2], pairs[1::2])}
    if len(values) * 2 != len(pairs) or any(not lang or not text.value for lang, text in values.items()):
        raise ValueError('Ambiguous native translation')
    return values


def _properties(owner, body, record, uid):
    if uid == record['id']:
        return owner
    sections = []
    if record['kind'] in native_tabular.kinds():
        for entry in native_tabular.collection(body, record['kind']):
            section, *fields = native_tabular.feature_ids(entry)
            if uid in fields:
                sections.append((section, native.val(native_tabular.common(entry)[2])))
    if sections:
        (section, title), = sections
        owner, = owner.findall(MD+'ChildObjects/'+MD+'TabularSection[@uuid="'+section+'"]')
        if owner.findtext(MD+'Properties/'+MD+'Name', '') != title:
            raise ValueError('Tabular section differs from previous XML')
    attr, = owner.findall(MD+'ChildObjects/'+MD+'Attribute[@uuid="'+uid+'"]')
    return attr


def _texts(node, old, new, scalar, edits):
    props, = node.findall(MD+'Properties')
    core = '{'+xml_namespaces.CORE+'}'
    prior, current = _translations(old), _translations(new)
    name, = props.findall(MD+'Name')
    if (list(prior) != list(current) or native.val(old[2]) != name.text
            or native.val(new[2]) != name.text or len(name)):
        raise ValueError('Unverified property identity or languages')
    comment, = props.findall(MD+'Comment')
    synonym, = props.findall(MD+'Synonym')
    items = synonym.findall(core+'item')
    if len(items) != len(prior) or len(synonym) != len(items) or (synonym.text or '').strip():
        raise ValueError('Translation list differs from previous XML')
    pairs = [(comment, old[4], new[4])]
    seen = set()
    for item in items:
        language, = item.findall(core+'lang')
        content, = item.findall(core+'content')
        lang = language.text
        if lang not in prior or lang in seen or len(language) or len(item) != 2:
            raise ValueError('Ambiguous translation language')
        seen.add(lang)
        pairs.append((content, prior[lang], current[lang]))
    for field, a, b in pairs:
        if (field.text or '') != a.value or field.attrib or len(field):
            raise ValueError('Property differs from previous XML')
        if a.value != b.value:
            scalar[field] = b.value
            edits.append((a.start, a.end, native.render(b)))


def declaration(before, after, xml, record):
    """Project only text edits that reproduce the entire selected native record."""
    root = ET.fromstring(xml)
    owner = declaration_node(root, record['id'], record['kind'], record['name'])
    if before == after:
        return xml
    left, body = _attributes(before, record)
    right, _ = _attributes(after, record)
    if [k for k, _ in left] != [k for k, _ in right] or len(dict(left)) != len(left):
        raise ValueError('Changed or ambiguous child registration')
    scalar, edits = {}, []
    for (key, old), (_, new) in zip(left, right):
        if native.render(old) == native.render(new):
            continue
        uid = native_identity.identifier(key)
        if sum(node.get('uuid') == uid for node in root.iter()) != 1:
            raise ValueError('Ambiguous property UUID')
        _texts(_properties(owner, body, record, uid), old, new, scalar, edits)
    if not edits or native.splice(before, before.decode('utf-8-sig'), edits) != after:
        raise ValueError('Other native declaration changes')
    return _replace(xml, root, scalar)


def _group_titles(raw):
    """Only explicit translations on identified revision 22 ordinary groups."""
    titles = {}
    for _, row in layout.control_rows(rules.forms.bundle(raw)[1], classes={layout.GROUP_CLASS}):
        extra = int(native.render(row[4]))
        if (native.render(row[0]) != '22' or extra not in (0, 1)
                or native.render(row[5+extra]) != '5'):
            continue
        identity = layout.control_identity(row, 6+extra)
        title = row[7+extra]
        if not isinstance(title, list) or native.render(title[0]) != '1':
            continue
        if int(native.render(title[1])) != len(title)-2:
            raise ValueError('Invalid native group translations')
        for language, text in title[2:]:
            key = (*identity, native.val(language))
            if not language.quoted or not text.quoted or key in titles:
                raise ValueError('Ambiguous native group translation')
            titles[key] = text
    return titles


def group_titles(before, after, xml):
    """Independent byte witness for rows output. Require the entire native diff to be explained."""
    old, new = _group_titles(before), _group_titles(after)
    if old.keys() != new.keys():
        return None
    edits = [(atom.start, atom.end, native.render(new[k])) for k,atom in old.items()
             if atom.value != new[k].value]
    if not edits or native.splice(before, before.decode('utf-8-sig'), edits) != after:
        return None
    root = ET.fromstring(xml)
    q, core = rules.forms.Q, '{'+xml_namespaces.CORE+'}'
    changes = {}
    for key, atom in old.items():
        if atom.value == new[key].value:
            continue
        number, name, lang = key
        group, = (g for g in root.iter(q+'UsualGroup') if g.get('id') == number and g.get('name') == name)
        item, = (i for i in group.findall(q+'Title/'+core+'item') if i.findtext(core+'lang') == lang)
        node, = item.findall(core+'content')
        if node.text != atom.value or not new[key].value:
            return None
        changes[node] = new[key].value
    return _replace(xml, root, changes)


def form_properties(before, after, xml):
    """Derive scalar layout changes, requiring an exact native round trip."""
    old, new = layout.native_properties(before), layout.native_properties(after)
    if old != new:
        if layout.explicit_properties(xml) != old:
            return None
        edits = {k:new.get(k) for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
        if layout.apply_xml(before, edits) == after:
            return layout.edit_properties(xml, edits)
        return None

    # Measured 4/59 layout and the canonical 2.21 spelling of AutoTitle.
    bundle = rules.forms.bundle(before)
    visual = bundle[1]
    if native.val(bundle[0]) != '4' or len(visual) != 60 or native.val(visual[0]) != '59':
        return None
    slot = visual[9]
    value = native.render(slot)
    if value not in ('0','1'):
        return None
    replacement = '0' if value == '1' else '1'
    if native.splice(before, before.decode('utf-8-sig'), [(slot.start, slot.end, replacement)]) != after:
        return None
    root = ET.fromstring(xml)
    q = rules.forms.Q
    if root.tag != q+'Form' or root.get('version') != '2.21' or len(root.findall(q+'AutoCommandBar')) != 1:
        return None
    marker = b'\r\n\t<AutoCommandBar '
    explicit = b'\r\n\t<AutoTitle>false</AutoTitle>'+marker
    if xml.count(marker) != 1:
        return None
    fields = root.findall(q+'AutoTitle')
    if value == '1' and not fields:
        return xml.replace(marker, explicit)
    if value == '0' and len(fields) == 1 and fields[0].text == 'false' and explicit in xml:
        return xml.replace(explicit, marker)
    return None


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
