"""Extract only proven new document fields from an addressed auxiliary declaration."""
from copy import deepcopy
from xml.etree import ElementTree as ET

from crs_tools.changes import xml_compare
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.formats.xml_qnames import MD, XSD, XSI
from crs_tools.metadata import native_features, native_identity, native_tabular

CORE = '{'+xml_namespaces.CORE+'}'
DOC = 'Document'


def _collections(body, slot):
    yield None, body[slot]
    for section in native_tabular.collection(body, DOC):
        yield native.val(native_tabular.common(section)[1][2]), native_tabular.attribute_row(section)


def compact(previous, body, layout):
    """Undo one suffix and require equality of every other native token."""
    slot = layout['inline_collections']['Attribute']['slot']
    template, = native.Parser(layout['template']).documents()
    if (len(body) != len(template) or native.render(body[1][0]) != native.render(template[1][0])
            or len(body[1]) != len(template[1])):
        return None
    reduced = deepcopy(body)
    groups = list(_collections(reduced, slot))
    prior = list(_collections(previous, slot))
    if [k for k,_ in prior] != [k for k,_ in groups]:
        return None
    additions = [(key, a, b) for (key,a),(_,b) in zip(prior,groups) if len(a) < len(b)]
    if len(additions) != 1:
        return None
    key, old, target = additions[0]
    if (len(old) <= 2 or native.render(target[1]) != str(len(target)-2)
            or native.render(old[1]) != str(len(old)-2)
            or native.render(body[slot][0]) != native.render(template[slot][0])):
        return None
    extra = target[len(old):]
    del target[len(old):]
    target[1] = old[1]
    if native.render(previous) != native.render(reduced):
        return None
    for i in (*layout['generated_slots'], 9):
        template[1][i] = body[1][i]
    fields = [target[0], native.atom(len(extra)), *extra]
    if key is None:
        template[slot] = fields
    else:
        section, = [s for s in native_tabular.collection(body, DOC)
                    if native.val(native_tabular.common(s)[1][2]) == key]
        template[native_tabular.layout(DOC)['slot']][1:] = [native.atom(1), [*section[:2], fields]]
    return key, old[2:], extra, native.text_bytes([template])


def _strings(items):
    if (not isinstance(items,list) or not items or native.render(items[0]) != str((len(items)-1)//2)
            or len(items)%2 != 1 or any(not isinstance(v,native.Atom) or not v.quoted or not v.value
                                       for v in items[1:])):
        raise ValueError('Invalid historical attribute translations')
    pairs = list(zip(items[1::2],items[2::2]))
    if len({lang.value for lang,_ in pairs}) != len(pairs):
        raise ValueError('Duplicate historical attribute language')
    return [(lang.value,text.value) for lang,text in pairs]


def profile(field, column, layout):
    """Accept only the measured default tails. Return the required TypeId or a boolean."""
    source = (native_tabular.layout(DOC)['attribute_template'] if column
              else layout['inline_collections']['Attribute']['template'])
    expected, = native.Parser(source).documents()
    props, checked = field[0][1], expected[0][1]
    common = props[1][1]
    if (native_identity.common_identity_uuid(common) != native_features.attribute_id(field)
            or not common[2].quoted or not common[2].value.isidentifier() or not common[4].quoted):
        raise ValueError('Invalid added attribute identity')
    checked[1][1][1][2] = native.atom(native_identity.identifier(native_features.attribute_id(field)))
    checked[1][1][2:5] = common[2:5]
    checked[4] = props[4]
    pattern = native_features.attribute_pattern(field)
    if not column and native.render(pattern) == '{"Pattern",{"B"}}':
        value = None
        checked[19] = [native.atom('B',True),native.atom(0)]
    elif (column and len(pattern)==2 and len(pattern[1])==2 and native.render(pattern[1][0])=='"#"'
          and not pattern[1][1].quoted):
        value = native_identity.identifier(native.val(pattern[1][1]))
    else:
        raise ValueError('Unsupported added document attribute type')
    checked[1][2] = pattern
    if native.render(field) != native.render(expected):
        raise ValueError('Unsupported added document attribute properties')
    return value


def _check(node, field, alias, column):
    props = field[0][1]
    common = props[1][1]
    if node.attrib != {'uuid':native_features.attribute_id(field)}:
        raise ValueError('Foreign converted attribute')
    attrs, = node
    if attrs.tag != MD+'Properties' or attrs.attrib:
        raise ValueError('Unexpected attribute properties')
    # The converter supplies XML spelling, not evidence for the values or default flags.
    expected = dict(Name=common[2].value, Synonym=_strings(common[3]), Comment=common[4].value,
                    Type=alias, PasswordMode='false', Format='', EditFormat='', ToolTip=_strings(props[4]),
                    MarkNegatives='false', Mask='', MultiLine='false', ExtendedEdit='false',
                    MinValue='', MaxValue='')
    if not column:
        expected.update(FillFromFillingValue='false', FillValue='false')
    expected.update(FillChecking='DontCheck', ChoiceFoldersAndItems='Items', ChoiceParameterLinks='',
                    ChoiceParameters='', QuickChoice='Auto', CreateOnInput='Auto', ChoiceForm='',
                    LinkByType='', ChoiceHistoryOnInput='Auto', Indexing='DontIndex',
                    FullTextSearch='Use', DataHistory='Use')
    if [v.tag for v in attrs] != [MD+k for k in expected]:
        raise ValueError('Incomplete converted attribute properties')
    for item,(key,value) in zip(attrs,expected.items()):
        flags = ({XSI+'nil':'true'} if key in ('MinValue','MaxValue') else
                 {XSI+'type':'xs:boolean'} if key=='FillValue' else {})
        if item.attrib != flags:
            raise ValueError('Unexpected converted attribute flags')
        if isinstance(value,list):
            if len(item)!=len(value) or (item.text or '').strip():
                raise ValueError('Invalid converted translations')
            for pair,texts in zip(item,value):
                if (pair.tag!=CORE+'item' or pair.attrib or (pair.text or '').strip()
                        or [v.tag for v in pair]!=[CORE+'lang',CORE+'content']
                        or any(len(v) or v.attrib or v.text!=s for v,s in zip(pair,texts))):
                    raise ValueError('Changed converted attribute translation')
        else:
            if key=='Type':
                if (item.text or '').strip():
                    raise ValueError('Unexpected attribute type content')
                item, = item
                if item.tag!=CORE+'Type' or item.attrib:
                    raise ValueError('Invalid converted attribute type')
            if len(item) or (item.text or '')!=value:
                raise ValueError('Converted attribute differs from native '+key)
    if any((v.tail or '').strip() for v in node.iter()) or any((v.text or '').strip() for v in (node,attrs)):
        raise ValueError('Unexpected attribute text')


def _nodes(raw, key):
    text = raw.decode('utf-8-sig')
    xml_namespaces.check_declarations(text, 'Invalid historical document XML')
    bindings = xml_namespaces.namespace_bindings(text)
    required = {'v8':xml_namespaces.CORE,'xs':XSD,'xsi':XSI[1:-1],
                'cfg':'http://v8.1c.ru/8.1/data/enterprise/current-config','':xml_namespaces.MD}
    if any(bindings.get(k)!=v for k,v in required.items()):
        raise ValueError('Foreign attribute XML namespace')
    root = ET.fromstring(raw)
    owner, = root.findall(MD+DOC)
    if key is not None:
        owner, = owner.findall(MD+'ChildObjects/'+MD+'TabularSection[@uuid="'+key+'"]')
    group, = owner.findall(MD+'ChildObjects')
    nodes = group.findall(MD+'Attribute')
    if not nodes or list(group)[:len(nodes)] != nodes:
        raise ValueError('Unexpected attribute position')
    return root, nodes, xml_compare.element_spans(raw,root,set(nodes))


def insert(original, converted, plan, aliases):
    key, prior, extra, _ = plan
    root, old, spans = _nodes(original,key)
    current, fields, offsets = _nodes(converted,key)
    if (len(fields) != len(extra) or root.get('version') != '2.20' or current.get('version') != '2.20'
            or [e.get('uuid') for e in old] != [native_features.attribute_id(a) for a in prior]):
        raise ValueError('Unexpected historical attribute registration or order')
    start, end = spans[old[-1]]
    indent = b'\r\n'+b'\t'*(5 if key else 3)
    if not original[:start].endswith(indent):
        raise ValueError('Unsupported attribute indentation')
    chunks = [original[:end]]
    for node, field, alias in zip(fields,extra,aliases,strict=True):
        _check(node,field,alias,key is not None)
        first,last = offsets[node]
        if not converted[:first].endswith(indent):
            raise ValueError('Incompatible converted indentation')
        chunks.extend((indent,converted[first:last]))
    return b''.join([*chunks,original[end:]])
