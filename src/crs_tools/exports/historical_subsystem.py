"""Project Subsystem Content from two adjacent CF states and a pinned XML declaration."""
from collections import Counter

from crs_tools.changes import declaration_name_projection, native_owner_paths, partial_subsystem_content as content
from crs_tools.exports import historical_types
from crs_tools.formats import native_metadata as native, xml_namespaces, xml_qnames
from crs_tools.metadata import native_object_reader as reader


def _split(raw):
    text = raw.decode('utf-8-sig')
    docs = native.Parser(text).documents()
    field = reader.subsystem_content_field(docs,legacy=True)
    order = tuple(value for value,_ in reader.subsystem_content_atoms(docs,legacy=True))
    if native.ZERO in order:
        raise ValueError('Zero subsystem member')
    return order, (raw.startswith(b'\xef\xbb\xbf'), text[:field.start], text[field.end:])


def _path(index, view, key):
    """Check each edge against the registered class and the pinned canonical path."""
    root = view.state['root_id']
    objects = index['objects']
    chain = native_owner_paths.owner_chain(view.state,key)
    if not chain:
        raise ValueError('Missing or cyclic subsystem dependency')
    parent, family, path = root, 'Configuration', 'Configuration.xml'
    for oid,kind,cls in chain:
        item = objects[oid]
        definition = item['definition']
        if not definition:
            raise historical_types.Unavailable('No verified declaration for subsystem reference')
        name = definition['name']
        if (item['parent_id'] != parent or item['class_id'] != cls or definition['kind'] != kind
                or not name.isidentifier()):
            raise ValueError('Foreign subsystem dependency')
        path = native_owner_paths.stored_path(family,path,kind,name)
        if definition['path'] != path:
            raise ValueError('Noncanonical subsystem dependency path')
        parent, family = oid, kind
    return native_owner_paths.stored_qualified_name(objects,root,key), chain


def _names(index,left,right,old,new,oid):
    labels = {}
    seen = {}
    counts, requested = Counter(old), Counter(new)
    verify = set(new)-set(old)
    for key in set(old)|set(new)|{oid}:
        if key not in left.state['objects'] or key not in right.state['objects']:
            # Native membership is authoritative, even if the previous XML is sparse.
            if (key in left.state['objects'] or key in right.state['objects'] or key == oid
                    or key in index['objects'] or key in index['entries']
                    or key in left.state['entries'] or key in right.state['entries']
                    or 'prior_dump' in index and key in index['prior_dump'][3]
                    or requested[key] > counts[key]):
                raise ValueError('Unverified unresolved subsystem reference')
            # _verified requires the original typed line verbatim at each native position.
            labels[key] = key
            continue
        label, chain = _path(index,left,key)
        if _path(index,right,key) != (label,chain) or seen.setdefault(label.casefold(),key) != key:
            raise ValueError('Ambiguous subsystem member or changed ownership')
        labels[key] = label
        for parent,_,_ in chain:
            prior = left.state['objects'][parent]
            current = right.state['objects'][parent]
            entry = index['entries'][parent]
            if entry['owner_id'] != parent or entry['version'] != prior['local']:
                raise ValueError('Foreign subsystem member version')
            if left.state['entries'][parent] != right.state['entries'][parent]:
                if prior['local'] == current['local']:
                    raise ValueError('Subsystem member changed under the same token')
                verify.add(key)
            elif prior['local'] != current['local']:
                verify.add(key)
    # Batch the owner and changed dependencies. Parse each registration tree once per side.
    verify.add(oid)
    for view in (left,right):
        actual = historical_types.registered(view,verify)
        if actual.keys()!=verify:
            raise ValueError('Incomplete subsystem member registrations')
        for key, definition in actual.items():
            item = index['objects'][key]['definition']
            if definition != (item['kind'],item['name'],item['path']):
                raise ValueError('Changed subsystem member registration')
    return labels


def _lines(names):
    if not names:
        return b'\t\t\t<Content/>\r\n'
    return (b'\t\t\t<Content>\r\n'+b''.join(
        ('\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">'+name+'</xr:Item>\r\n').encode()
        for name in names)+b'\t\t\t</Content>\r\n')


def _verified(xml,raw,order,labels):
    tree, scopes = xml_namespaces.parse(xml.decode('utf-8-sig'))
    field, = tree[0].findall(content.CONTENT)
    items = list(content.items(tree,scopes))
    names = [labels[key] for key in order]
    if (len(field)!=len(order) or [p for p,_,_ in items] != list(range(len(order)))
            or [v for _,_,v in items] != names or field.attrib or (field.text or '').strip()
            or any(set(node.attrib)!={xml_qnames.XSI+'type'} or len(node) or (node.tail or '').strip()
                   for _,node,_ in items)):
        raise ValueError('Unverified typed subsystem Content positions')
    positions = content.positions(xml)
    content.verify_positions(raw,{label:dict(owner_id=key,positions=positions[label])
                                   for key,label in labels.items() if label in positions},legacy=True)
    block = _lines(names)
    if xml.count(block)!=1:
        raise historical_types.Unavailable('Unsupported subsystem XML formatting')
    return block


def project(context,record,original,prior,raw,names):
    left,right,index = context
    oid = record['id']
    old, before = _split(prior)
    new, after = _split(raw)
    root = left.state['root_id']
    if (before != after or left.state['entries'][root]!=right.state['entries'][root]
            or left.state['objects'][oid]['externals'] != right.state['objects'][oid]['externals']):
        return None
    labels = _names(index,left,right,old,new,oid)
    if (not declaration_name_projection.accepts(record['path']) or names[oid]!=labels[oid]
            or any(record[k]!=index['objects'][oid]['definition'][k] for k in ('kind','name','path'))):
        raise ValueError('Foreign historical subsystem path')
    block = _verified(original,prior,old,labels)
    result = original.replace(block,_lines([labels[key] for key in new]),1)
    _verified(result,raw,new,labels)
    return result
