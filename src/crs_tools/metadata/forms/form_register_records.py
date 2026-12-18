"""Verify DocumentObject movement paths and the register links they emit."""
from crs_tools.metadata.forms import native_form_reader
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_object_profiles

COLLECTION = 'RegisterRecords'
MARKER = '-8'
FORM = native_form_reader.Q


def declared_paths(root, attribute):
    alias = attribute.get('name')
    if not alias:
        return set()
    prefix = alias + '.' + COLLECTION
    values = [node.text for node in root.iter(FORM+'DataPath')]
    values += [node.text for node in attribute.findall(FORM+'UseAlways/'+FORM+'Field')]
    values += [node.get('table') for node in attribute.findall(FORM+'Columns/'+FORM+'AdditionalColumns')]
    return {path for path in values if path and (path==prefix or path.startswith(prefix+'.'))}


def _registry(owner, platform):
    rule = native_object_profiles.layout('Document', platform)['reference_lists'][COLLECTION]
    rows = native_at(owner, rule['path'])
    template = s.Parser(rule['item_template']).documents()[0]
    if (not isinstance(rows,list) or len(rows)<2 or s.val(rows[0])!='0'
            or s.val(rows[1])!=str(len(rows)-2)):
        raise ValueError('Invalid document register collection')
    result = set()
    for row in rows[2:]:
        if (not isinstance(row,list) or len(row)!=3 or not isinstance(row[2],list) or len(row[2])!=2
                or s.render(row[:2])!=s.render(template[:2]) or s.val(row[2][0])!=s.val(template[2][0])):
            raise ValueError('Invalid document register reference')
        oid = s.guid(s.val(native_at(row,rule['id_path'])))
        if oid in result:
            raise ValueError('Duplicate document register reference')
        result.add(oid)
    return result, set(rule['target'])


def declared_links(paths, owner, index):
    names = {path.split('.',3)[2] for path in paths if path.count('.')>=2}
    if not names:
        return set()
    if index is None:
        raise ValueError('Document movements require the final metadata index')
    registered, kinds = _registry(owner,index.platform)
    matches = {}
    for oid in registered & index.inventory.keys():
        record = index.inventory[oid]
        name = record['name']
        if name not in names or record['kind'] not in kinds:
            continue
        if name in matches:
            raise ValueError('Ambiguous register in document movements: '+name)
        index.facts(oid)
        matches[name] = oid
    if names-matches.keys():
        raise ValueError('Register not registered for document movements: '+', '.join(sorted(names-matches.keys())))
    return set(matches.values())


def _native_register(row, offset):
    if (not isinstance(row,list) or len(row)<offset+2 or not isinstance(row[0],s.Atom)
            or s.val(row[0])!=str(len(row)-1)):
        return None
    marker, reference = row[offset:offset+2]
    if (not isinstance(marker,list) or len(marker)!=1 or not isinstance(marker[0],s.Atom)
            or s.val(marker[0])!=MARKER):
        return None
    if not isinstance(reference,list) or len(reference)!=2 or s.val(reference[0])!='0':
        raise ValueError('Invalid native document movement reference')
    return s.guid(s.val(reference[1]))


def native_links(form, type_id):
    pattern = '{"Pattern",{"#",'+type_id+'}}'
    attributes = [entry for entry in native_form_reader.attribute_entries(form)
                  if s.val(entry[10])=='1' and s.render(entry[5])==pattern]
    links = set()
    for entry in attributes:
        relative = entry[8]
        if (isinstance(relative,list) and len(relative)>=2 and isinstance(relative[0],s.Atom)
                and s.val(relative[0])=='0' and s.val(relative[1])==str(len(relative)-2)):
            links.update(oid for row in relative[2:] if (oid := _native_register(row,1)))
    if not attributes:
        return links
    attribute_ids = {s.render(entry[1]) for entry in attributes}
    pending = [form[1],form[3]]
    while pending:
        row = pending.pop()
        if (len(row)>=4 and isinstance(row[1],list) and len(row[1])==1
                and isinstance(row[1][0],s.Atom) and s.render(row[1]) in attribute_ids):
            oid = _native_register(row,2)
            if oid:
                links.add(oid)
        pending.extend(item for item in row if isinstance(item,list))
    return links


def bound_links(form, index, parent):
    if index is None:
        return set()
    document = index.inventory.get(parent)
    if document is None or document['kind']!='Document':
        return set()
    type_id, type_owner = index.reference('cfg:DocumentObject.'+document['name'])
    if type_owner!=parent:
        raise ValueError('Document movements refer to another document type')
    links = native_links(form,type_id)
    if links:
        owner = s.Parser(index.image[parent].decode('utf-8-sig')).documents()[0]
        registered, kinds = _registry(owner,index.platform)
        if not links<=registered:
            raise ValueError('Native form refers to a register outside its document movements')
        for oid in links:
            if index.inventory.get(oid,{}).get('kind') not in kinds:
                raise ValueError('Unverified register for native document movements: '+oid)
            index.facts(oid)
    return links
