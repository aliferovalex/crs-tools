"""Verify a copied form group and a rebound command against the adjacent CF form."""
from base64 import b64decode
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.changes import form_conditional_appearance as rules, form_layout_properties as layout
from crs_tools.changes import xml_compare, xml_metadata_references
from crs_tools.formats import native_metadata as n, xml_namespaces
from crs_tools.metadata.forms import native_form_reader as forms


def _require(condition):
    if not condition:
        raise ValueError('Unverified historical form controls')


def _empty(form):
    block, root, _, _ = rules.storage(form[3], len(forms.attribute_entries(form)))
    _require(len(block) == 2 and n.render(block[0]) == '0' and not root.attrib)
    token = block[-1]
    raw = b64decode(''.join(n.render(token)[len(rules.BASE64_MARKER):-1].split()), validate=True)
    return token, raw, root


def settings_before(before, after):
    """Align only the known empty storage spelling for the layout verifier."""
    old, new = forms.bundle(before), forms.bundle(after)
    if n.render(old[3]) == n.render(new[3]):
        return before
    token, raw, root = _empty(old)
    other, target, empty = _empty(new)
    child, = root
    suffix = b'>\r\n\t<outputParameters/>\r\n</Settings>'
    _require(child.tag == rules.SETTINGS+'outputParameters' and not child.attrib and not len(child)
             and not child.text and not len(empty) and not empty.text and raw.endswith(suffix)
             and raw[:-len(suffix)]+b'/>' == target)
    old[3][-1] = other
    _require(n.render(old[3]) == n.render(new[3]))
    return n.splice(before, before.decode('utf-8-sig'), [(token.start,token.end,n.render(other))])


def _id(token):
    number = n.render(token)
    _require(number.isascii() and number.isdecimal() and str(int(number)) == number and int(number)>0)
    return number


def _name(token):
    _require(token.quoted and token.value.isidentifier())
    return token.value


def _commands(table):
    _require(n.render(table[0]) == '0' and n.render(table[1]) == str(len(table)-2))
    result, names = {}, set()
    for row in table[2:]:
        _require(n.render(row[0]) == '9' and len(row[1]) == 2)
        code, name = _id(row[1][0]), _name(row[2]).casefold()
        _require(code not in result and name not in names)
        names.add(name)
        result[code] = row
    return result


def _texts(values, label, tabs):
    _require(n.render(values[0]) == '1' and n.render(values[1]) == str(len(values)-2) and len(values)>2)
    result, seen = ['<'+label+'>'], set()
    for lang,text in values[2:]:
        _require(lang.quoted and text.quoted and lang.value and text.value and lang.value not in seen)
        seen.add(lang.value)
        result.extend(('\t<v8:item>', '\t\t<v8:lang>'+escape(lang.value)+'</v8:lang>',
                       '\t\t<v8:content>'+escape(text.value)+'</v8:content>', '\t</v8:item>'))
    return ('\r\n'+tabs).join(result+['</'+label+'>'])


def _command(row):
    return '\r\n\t\t'.join([
        f'<Command name="{_name(row[2])}" id="{_id(row[1][0])}">',
        '\t'+_texts(row[3], 'Title', '\t'*3), '\t'+_texts(row[4], 'ToolTip', '\t'*3),
        '\t<Action>'+_name(row[8])+'</Action>', '</Command>']).encode()


def _group(row, commands, tabs):
    # Legacy group 22 with one hyperlink (button 31). No standard or external command.
    _require(len(row)==33 and n.render(row[0])=='22' and n.render(row[4])=='1'
             and n.render(row[6])=='5' and n.render(row[22])=='1'
             and n.render(row[23])==layout.BUTTON_CLASS)
    button = row[24]
    _require(len(button)==53 and n.render(button[0])=='31' and n.render(button[3])=='1')
    command = commands[_id(button[9][0])]
    _require(n.render(command[1]) == n.render(button[9]))
    identities = [layout.control_identity(control,slot) for control,slot in
                  ((row,7),(row[28],6),(button,6),(button[33],6))]
    def tag(i, name):
        number,title = identities[i]
        _require(title.isidentifier())
        return f'<{name} name="{title}" id="{number}"'
    xml = ('\r\n'+tabs).join([
        tag(0,'UsualGroup')+'>', '\t'+_texts(row[8],'Title',tabs+'\t'),
        '\t'+_texts(row[9],'ToolTip',tabs+'\t'), '\t<Group>Vertical</Group>',
        '\t<Behavior>Collapsible</Behavior>', '\t<ControlRepresentation>Picture</ControlRepresentation>',
        '\t<Representation>None</Representation>', '\t'+tag(1,'ExtendedTooltip')+'/>',
        '\t<ChildItems>', '\t\t'+tag(2,'Button')+'>', '\t\t\t<Type>Hyperlink</Type>',
        '\t\t\t<CommandName>Form.Command.'+_name(command[2])+'</CommandName>',
        '\t\t\t'+tag(3,'ExtendedTooltip')+'/>', '\t\t</Button>', '\t</ChildItems>', '</UsualGroup>'])
    return xml.encode(), identities


def _groups(form):
    result = {}
    for _,row in layout.control_rows(form[1], classes={layout.GROUP_CLASS}):
        identity = layout.control_identity(row, 6+int(n.render(row[4])))
        _require(identity not in result)
        result[identity] = row
    return result


def _transition(old, new):
    # Restore the predecessor in the parsed copy. Every other token must agree.
    before, after = _groups(old), _groups(new)
    parent, = [k for k in before if len(after[k]) == len(before[k])+2]
    first, last = before[parent], after[parent]
    count = int(_id(first[22]))
    stop = 23+2*count
    _require(n.render(first[0])=='22' and n.render(first[4])=='1' and len(first)==31+2*count
             and n.render(last[22])==str(count+1) and n.render(first[stop-2])==layout.GROUP_CLASS
             and n.render(last[stop])==layout.GROUP_CLASS)
    sample, added = first[stop-1], last.pop(stop+1)
    del last[stop]
    last[22] = first[22]
    commands, updated = _commands(old[5]), _commands(new[5])
    code, = [k for k,v in commands.items() if n.render(v)!=n.render(updated[k])]
    prior, current = commands[code], updated[code]
    _require(len(prior)==len(current)==19 and n.render(added[24][9])==n.render(current[1]))
    saved = prior[:]
    for slot in (2,3,4,8):
        prior[slot] = current[slot]
    _require(n.render(old)==n.render(new))
    prior[:] = saved
    return parent, count, sample, added, code


def project(before, after, xml):
    """The module has already been factored out. Prove the whole remaining layout."""
    original = forms.bundle(settings_before(before,after))
    current = forms.bundle(after)
    _require(n.render(original[0])=='4' and n.render(original[1][0])=='50')
    commands = _commands(original[5])
    parent, count, sample, added, code = _transition(original,current)
    old = commands[code]
    root, _ = xml_namespaces.parse(xml.decode('utf-8-sig'))
    _require(root.tag==forms.Q+'Form' and root.get('version')=='2.20')
    group, = [v for v in root.iter(forms.Q+'UsualGroup') if v.get('id')==parent[0]]
    _require(group.get('name')==parent[1])
    children, = group.findall(forms.Q+'ChildItems')
    _require(len(children)==count)
    sibling = children[-1]
    table, = root.findall(forms.Q+'Commands')
    _require([(v.tag,v.get('id'),v.get('name')) for v in table] ==
             [(forms.Q+'Command',k,_name(v[2])) for k,v in commands.items()])
    command = table[list(commands).index(code)]
    spans = xml_compare.element_spans(xml,root,{command,sibling})
    start, end = spans[sibling]
    left, right = spans[command]
    tabs = xml[xml.rindex(b'\n',0,start)+1:start].decode()
    _require(tabs and not tabs.strip('\t'))
    template, _ = _group(sample, commands, tabs)
    target = _commands(current[5])
    insert, items = _group(added, target, tabs)
    _require(xml[start:end]==template and xml[left:right]==_command(old))
    _require(_id(sample[24][9][0])!=code and not any(
        v.text=='Form.Command.'+_name(old[2]) for v in root.iter(forms.Q+'CommandName')))
    used = list(root.find(forms.Q+'ChildItems').iter())
    ids = {v.get('id') for v in used}
    names = {v.get('name','').casefold() for v in used}
    for number,name in items:
        _require(number not in ids and name.casefold() not in names)
        ids.add(number)
        names.add(name.casefold())
    for source,dest,slots in ((sample,added,(1,7,8,9)), (sample[28],added[28],(1,6)),
                              (sample[24],added[24],(1,6,9)), (sample[24][33],added[24][33],(1,6))):
        for slot in slots:
            source[slot] = dest[slot]
    _require(n.render(sample)==n.render(added))
    return xml_metadata_references.apply_edits(xml, [
        (end,end,b'\r\n'+tabs.encode()+insert), (left,right,_command(target[code]))])
