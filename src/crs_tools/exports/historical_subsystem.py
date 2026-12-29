"""Project Subsystem Content from two adjacent CF states and a pinned XML declaration."""
from collections import Counter

from crs_tools.changes import declaration_name_projection, native_owner_paths, partial_subsystem_content as content
from crs_tools.exports import historical_types
from crs_tools.formats import native_metadata as native, xml_namespaces, xml_qnames
from crs_tools.metadata import native_collections, native_object_reader as reader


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
        if oid not in objects:
            raise ValueError('Missing subsystem member binding')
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


def _names(index,left,right,old,new,oid,transition=None):
    """The predecessor proves old names only. A matching name never transfers a UUID."""
    target = transition.target if transition else index
    counts, requested = Counter(old), Counter(new)
    labels = {}, {}
    seen = {}, {}
    verify = {oid}, {oid}
    for key in counts.keys() | requested.keys() | {oid}:
        present = key in left.state['objects'], key in right.state['objects']
        if not all(present):
            if key == oid or (not present[0] and (
                    key in index['objects'] or key in index['entries'] or key in left.state['entries']
                    or 'prior_dump' in index and key in index['prior_dump'][3])):
                raise ValueError('Unverified previous subsystem reference')
            if not present[1] and (key in target['objects'] or key in right.state['entries']
                                   or requested[key] > counts[key]):
                raise ValueError('Unverified unresolved subsystem reference')
            if any(present):
                if not transition or key not in (transition.removed if present[0] else transition.added):
                    raise ValueError('Missing structural proof for subsystem reference')
            for side,exists in enumerate(present):
                if not exists:
                    labels[side][key] = key
        chains = []
        check = not all(present) or key not in counts
        for side,(data,view) in enumerate(((index,left),(target,right))):
            if not present[side]:
                continue
            label,chain = _path(data,view,key)
            if not all(present):
                # The first missing edge must be in the surviving parent's registration delta.
                other = left if side else right
                edge,kind,_ = next(row for row in chain if row[0] not in other.state['objects'])
                parent = view.state['objects'][edge]['parent_id']
                lists = transition.plans.get(parent,{}).get(kind)
                if not lists or edge not in lists[side] or edge in lists[1-side]:
                    raise ValueError('Missing subsystem dependency registration delta')
            chains.append(chain)
            if seen[side].setdefault(label.casefold(),key) != key:
                raise ValueError('Ambiguous subsystem member')
            labels[side][key] = label
            for parent,_,_ in chain:
                if not side:
                    entry = index['entries'][parent]
                    if (entry['owner_id'] != parent
                            or entry['version'] != left.state['objects'][parent]['local']):
                        raise ValueError('Foreign subsystem member version')
                if parent not in view.state['entries']:
                    raise ValueError('Missing native member body')
        if all(present):
            if chains[0] != chains[1]:
                raise ValueError('Changed subsystem ownership or class')
            if labels[0][key] != labels[1][key]:
                if not transition or key not in transition.moving or key == oid:
                    raise ValueError('Unverified subsystem member rename')
                check = True
            for parent,_,_ in chains[0]:
                if left.state['objects'][parent]['local'] != right.state['objects'][parent]['local']:
                    check = True
                elif left.state['entries'][parent] != right.state['entries'][parent]:
                    raise ValueError('Subsystem member changed under the same token')
        if check:
            for side,exists in enumerate(present):
                if exists:
                    verify[side].add(key)
    for side,(data,view) in enumerate(((index,left),(target,right))):
        actual = historical_types.registered(view,verify[side])
        if actual.keys()!=verify[side]:
            raise ValueError('Incomplete subsystem member registrations')
        for key, definition in actual.items():
            item = data['objects'][key]['definition']
            if definition != (item['kind'],item['name'],item['path']):
                raise ValueError('Changed subsystem member registration')
    return labels


def _root_matches(left,right,transition):
    root = left.state['root_id']
    if left.state['entries'][root]==right.state['entries'][root]:
        return True
    if (not transition or root not in transition.plans
            or left.state['objects'][root]['local']==right.state['objects'][root]['local']):
        return False
    # The structural planner already verified both complete registration lists.
    def properties(view):
        return native_collections.project_root_members(
            historical_types.body_bytes(view,root),root,view.state['platform'],set())
    return native_collections.same_root_xml(properties(left), properties(right), root, left.state['platform'])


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


def project(context,record,original,prior,raw,names,*,transition=None):
    left,right,index = context
    oid = record['id']
    old, before = _split(prior)
    new, after = _split(raw)
    if (before != after or not _root_matches(left,right,transition)
            or left.state['objects'][oid]['externals'] != right.state['objects'][oid]['externals']):
        return None
    labels, target = _names(index,left,right,old,new,oid,transition)
    if (not declaration_name_projection.accepts(record['path']) or names[oid]!=labels[oid]
            or any(record[k]!=index['objects'][oid]['definition'][k] for k in ('kind','name','path'))):
        raise ValueError('Foreign historical subsystem path')
    block = _verified(original,prior,old,labels)
    result = original.replace(block,_lines([target[key] for key in new]),1)
    _verified(result,raw,new,target)
    return result
