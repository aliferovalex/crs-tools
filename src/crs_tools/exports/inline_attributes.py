"""Append verified primitive fields to a Designer declaration and its inventory."""
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.changes import xml_compare, xml_metadata_references
from crs_tools.formats import native_metadata as n, xml_namespaces
from crs_tools.formats.xml_qnames import MD, XSD, XSI
from crs_tools.metadata import metadata_structure, native_features, native_identity, native_inline, native_tabular


def translations(common):
    if (len(common) != 9 or n.render(common[0]) != '3' or not isinstance(common[3],list)
            or not common[3] or n.render(common[3][0]) != str((len(common[3])-1)//2)
            or len(common[3]) % 2 != 1
            or not all(isinstance(v,n.Atom) and v.quoted for v in (common[2],*common[3][1:],common[4]))):
        raise ValueError('Unsupported native text properties')
    values = {lang.value:value for lang,value in zip(common[3][1::2],common[3][2::2])}
    if (len(values)*2+1 != len(common[3]) or any(not k or not v.value for k,v in values.items())):
        raise ValueError('Ambiguous native translation')
    return values


def _type(pattern):
    token = n.render(pattern)
    if token == '{"Pattern",{"B"}}':
        return ['<v8:Type>xs:boolean</v8:Type>']
    if token == '{"Pattern",{"D"}}':
        return ['<v8:Type>xs:dateTime</v8:Type>', '<v8:DateQualifiers>',
                '\t<v8:DateFractions>DateTime</v8:DateFractions>', '</v8:DateQualifiers>']
    if len(pattern) == 2 and n.render(pattern[0])=='"Pattern"' and isinstance(pattern[1],list):
        parts = [n.render(v) for v in pattern[1]]
        if len(parts)==4 and parts[0]=='"N"' and parts[3]=='0':
            digits, fraction = map(int, parts[1:3])
            if 1 <= digits <= 38 and 0 <= fraction <= digits and parts[1:3]==[str(digits),str(fraction)]:
                return ['<v8:Type>xs:decimal</v8:Type>', '<v8:NumberQualifiers>',
                        f'\t<v8:Digits>{digits}</v8:Digits>', f'\t<v8:FractionDigits>{fraction}</v8:FractionDigits>',
                        '\t<v8:AllowedSign>Any</v8:AllowedSign>', '</v8:NumberQualifiers>']
    raise ValueError('Unverified added attribute type')


def _scalar(tag, value):
    if value.strip()!=value or any(c in value for c in '\r\n\t'):
        raise ValueError('Unsupported property whitespace')
    return f'<{tag}>{escape(value)}</{tag}>' if value else f'<{tag}/>'


def _field(entry, layout, header):
    """Match every slot except identity, text and the separately verified type."""
    uid = native_identity.identifier(native_features.attribute_id(entry))
    common = native_identity.common_identity(entry,uid)
    name = n.val(common[2])
    if not name.isidentifier():
        raise ValueError('Invalid attribute name')
    labels = translations(common)
    pattern = native_features.attribute_pattern(entry)
    expected, = n.Parser(layout['attribute_template']).documents()
    if header:
        expected[0][0] = n.atom(5)
    sample = expected[0][1][1]
    sample[1][1][2] = n.atom(uid)
    sample[1][2:5] = common[2:5]
    sample[2] = pattern
    if n.render(entry)!=n.render(expected):
        raise ValueError('Unknown native attribute settings')
    lines = [_scalar('Name',name)]
    if labels:
        lines.append('<Synonym>')
        for lang,value in labels.items():
            lines.extend(['\t<v8:item>', '\t\t'+_scalar('v8:lang',lang),
                          '\t\t'+_scalar('v8:content',value.value), '\t</v8:item>'])
        lines.append('</Synonym>')
    else:
        lines.append('<Synonym/>')
    lines.extend([_scalar('Comment',common[4].value), '<Type>'])
    lines.extend('\t'+v for v in _type(pattern))
    lines.append('</Type>')
    for tag, (_,attrs,text,children) in layout['attribute_defaults'].items():
        if header and tag=='FillChecking':
            lines.extend(['<FillFromFillingValue>false</FillFromFillingValue>', '<FillValue xsi:nil="true"/>'])
        if children or attrs and attrs!={XSI+'nil':'true'}:
            raise ValueError('Unknown attribute profile')
        lines.append(f'<{tag} xsi:nil="true"/>' if attrs else _scalar(tag,text))
    return [f'<Attribute uuid="{uid}">','\t<Properties>',
            *('\t\t'+v for v in lines),'\t</Properties>','</Attribute>']


def _collection(body, kind, section, name):
    if section is None:
        rule, = [v['native'] for v in metadata_structure.profile(kind)['collections'] if v['xml_name']=='Attribute']
        native_inline.entries(body,rule)
        return native_inline.at(body,rule['path'])
    row, = [r for r in native_tabular.collection(body,kind) if native_tabular.feature_ids(r)[0]==section]
    if n.val(native_tabular.common(row)[2])!=name:
        raise ValueError('Mismatched tabular section name')
    return native_tabular.attribute_row(row)


def _extend_block(inventory, oid, additions, existing):
    left,right = inventory[1][oid]
    if not right.startswith(b'">\r\n') or not right.endswith(b'\t\t</Metadata>\r\n'):
        raise ValueError('Unsupported nested inventory')
    def line(key,name):
        return f'\t\t\t<Metadata name="{name}" id="{key}"/>\r\n'.encode()
    node = ET.fromstring(left + inventory[4][oid].encode() + right)
    rows = {native_identity.identifier(r.get('id','')):r.get('name','') for r in node}
    ids = [b'id="'+key.encode()+b'"' for key in additions]
    def render():
        return b'">\r\n'+b''.join(line(k,rows[k]) for k in sorted(rows))+b'\t\t</Metadata>\r\n'
    if (len(node)!=len(rows) or render()!=right or not existing.items() <= rows.items() or
            additions.keys() & inventory[3].keys() or
            any(key in suffix for _,suffix in inventory[1].values() for key in ids) or
            {v.casefold() for v in additions.values()} & {v.casefold() for v in rows.values()}):
        raise ValueError('Inconsistent attribute inventory')
    rows.update(additions)
    return left,render()


def append(xml, record, old, new, added, inventory, edits):
    """Use the native order for XML and the checked UUID order for ConfigDumpInfo."""
    kind, oid = record['kind'],record['id']
    if kind not in ('Document','Catalog') or inventory is None or inventory[3].get(oid)!=kind+'.'+record['name']:
        raise ValueError('Unverified inline registration')
    layout = native_tabular.layout(kind)
    root, scopes = xml_namespaces.parse(xml.decode('utf-8-sig'))
    owner, = root
    if any(v.get('uuid') in added for v in root.iter()):
        raise ValueError('Duplicate attribute UUID')
    sections = {None:owner}
    for node in owner.findall(MD+'ChildObjects/'+MD+'TabularSection'):
        key = native_identity.identifier(node.get('uuid',''))
        if key in sections:
            raise ValueError('Ambiguous tabular section')
        sections[key] = node
    inserts, registrations, existing = [], {}, {}
    for section,node in sections.items():
        if section is None and not node.findall(MD+'ChildObjects/'+MD+'Attribute'):
            continue
        name = node.findtext(MD+'Properties/'+MD+'Name')
        row = _collection(new,kind,section,name)
        ids = [native_features.attribute_id(r) for r in row[2:]]
        if not added.intersection(ids):
            continue
        previous = _collection(old,kind,section,name)
        original = [native_features.attribute_id(r) for r in previous[2:]]
        if (not original or ids[:len(original)]!=original or not set(ids[len(original):]) <= added
                or (section is None and kind!='Document')):
            raise ValueError('Not a proven attribute append')
        attributes = node.findall(MD+'ChildObjects/'+MD+'Attribute')
        if [a.get('uuid') for a in attributes]!=original:
            raise ValueError('Attribute collection differs from Git')
        parent, = node.findall(MD+'ChildObjects')
        scope = scopes[parent]
        if (scope.get('')!=xml_namespaces.MD or scope.get('v8')!=xml_namespaces.CORE
                or scope.get('xsi')!=XSI[1:-1] or scope.get('xs')!=XSD):
            raise ValueError('Unexpected namespace bindings')
        prefix = inventory[3][oid]
        if section:
            prefix += '.TabularSection.'+name
            existing[section] = prefix
        names = set()
        for i,entry in enumerate(row[2:]):
            key = ids[i]
            name = n.val(native_identity.common_identity(entry,key)[2])
            if name.casefold() in names or (i<len(original) and
                    attributes[i].findtext(MD+'Properties/'+MD+'Name')!=name):
                raise ValueError('Ambiguous attribute name')
            names.add(name.casefold())
            (existing if i<len(original) else registrations)[key] = prefix+'.Attribute.'+name
        anchor = attributes[-1]
        start,end = xml_compare.element_spans(xml,root,{anchor})[anchor]
        indent = xml[xml.rfind(b'\n',0,start)+1:start]
        if not indent or indent.strip(b'\t') or xml[end:end+2]!=b'\r\n':
            raise ValueError('Unsupported attribute indentation')
        entries = row[len(previous):]
        lines = [line for entry in entries for line in _field(entry,layout,section is None)]
        inserts.append((end,end,b''.join(b'\r\n'+indent+line.encode() for line in lines)))
        edits.append((previous[1].start,previous[1].end,str(len(ids))))
        multiline = row[2].start-row[1].end>1
        encode = n.render_native_text if multiline else n.render
        suffix = ''.join((',\r\n' if multiline else ',')+encode(entry) for entry in entries)
        edits.append((previous[-1].end,previous[-1].end,suffix))
    if registrations.keys()!=added:
        raise ValueError('Unaccounted inline registrations')
    return xml_metadata_references.apply_edits(xml,inserts),_extend_block(inventory,oid,registrations,existing)
