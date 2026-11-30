"""Transfer whole verified stored collections without serializing properties."""
import hashlib
import compiled_graph
import native_configuration_reader,native_object_reader
import native_metadata as native


def groups(raw,oid,kind,platform,extra=()):
    text=raw.decode('utf-8-sig');docs=native.Parser(text).documents()
    if len(docs)!=1:raise ValueError('Stored collection preservation requires one object definition')
    if kind=='Configuration':native_configuration_reader.common_properties(docs,oid,platform)
    else:compiled_graph.common_identity(docs,oid)
    rows=native_object_reader.stored_collections(docs[0],kind,extra);nodes={}
    def visit(node):
        if not isinstance(node,list):return
        if node and isinstance(node[0],native.Atom) and native.val(node[0]) in rows:
            nodes[native.val(node[0])]=node;return
        for child in node:visit(child)
    visit(docs)
    return text,rows,nodes


def splice(raw,text,edits):
    for start,end,value in sorted(edits,reverse=True):
        text=text[:start]+value+text[end:]
    bom=b'\xef\xbb\xbf'
    return (bom if raw.startswith(bom) else b'')+text.encode('utf-8')


def member_atoms(text,node):
    """Keep the original spelling of proven UUID atoms."""
    return {compiled_graph.identifier(native.val(atom)):text[atom.start:atom.end].rstrip() for atom in node[2:]}


def project_root_members(raw,oid,platform,available):
    """Limit a temporary export root to children with available native bodies."""
    text,prior,nodes=groups(raw,oid,'Configuration',platform)
    projected={cls:[child for child in children if child in available] for cls,children in prior.items()}
    edits=[]
    for cls,children in projected.items():
        if children==prior[cls]:continue
        node=nodes[cls]
        atoms=member_atoms(text,node)
        value='{'+','.join((cls,str(len(children)),*(atoms[child] for child in children)))+'}'
        edits.append((node.start,node.end,value))
    result=splice(raw,text,edits)
    if groups(result,oid,'Configuration',platform)[1]!=projected:
        raise ValueError('Scoped root collections differ from the available native bodies')
    return result


def transplant_root(source,compiled,oid,platform,expected,replacements,*,carried=None):
    """Replace only slots whose compiler-produced UUID order matches the plan."""
    return edit_collections(source,compiled,oid,'Configuration',platform,expected,replacements,carried or {},
        keep_source_body=True,reviewing=False)


def edit_collections(source,target,oid,kind,platform,expected,replacements,carried,*,keep_source_body,reviewing):
    old,prior,old_nodes=groups(source,oid,kind,platform,expected.values())
    actual={child:cls for cls,children in prior.items() for child in children}
    if actual!=expected:raise ValueError('Source native collections differ from coherent child ownership')
    if replacements.keys()-prior.keys():raise ValueError('Source owner lacks a requested stored collection slot')
    extra=set(expected.values())|replacements.keys()
    new,current,new_nodes=groups(target,oid,kind,platform,extra)
    if carried.keys()-replacements.keys():raise ValueError('Unexpected carried collection')
    edits=[];proof={};planned=dict(prior if keep_source_body else current)
    for cls,children in sorted(replacements.items()):
        members=list(children)
        opaque=set(carried.get(cls,()))
        if not opaque<=set(prior[cls])&set(members):raise ValueError('Carried root UUID is absent from its source or target collection: '+cls)
        projected=members if reviewing else [child for child in members if child not in opaque]
        if current.get(cls)!=projected:raise ValueError('Compiled root collection differs from requested UUID order: '+cls)
        if any(child in expected and expected[child]!=cls for child in members):
            raise ValueError('Existing root child cannot change class: '+cls)
        if keep_source_body and prior[cls]==members:continue
        left=old_nodes[cls];right=new_nodes[cls];value=new[right.start:right.end]
        if opaque:
            original=member_atoms(old,left);compiled=member_atoms(new,right)
            if reviewing:
                if any(compiled[child]!=original[child] for child in opaque):
                    raise ValueError('Carried root UUID bytes differ from source: '+cls)
            else:
                # Only rebuild the native registration row's count and ordered
                # UUID atoms. Application properties still come from ibcmd-rs.
                slots=[original[child] if child in opaque else compiled[child] for child in members]
                value='{'+','.join((cls,str(len(slots)),*slots))+'}'
        node=left if keep_source_body else right
        edits.append((node.start,node.end,value))
        proof[cls]=dict(count=len(members),sha256=hashlib.sha256(value.encode('utf-8')).hexdigest())
        if opaque:proof[cls]['carried']=sorted(opaque)
        planned[cls]=members
    result=splice(source,old,edits) if keep_source_body else splice(target,new,edits)
    _,final,_=groups(result,oid,kind,platform,extra)
    if final!=planned:raise ValueError('Final collections differ from requested UUID order')
    return result,proof


def verify_root_transplant(source,target,oid,platform,expected,replacements,*,carried=None):
    """Rebuild from the authenticated source and reject bytes outside the plan."""
    rebuilt,proof=edit_collections(source,target,oid,'Configuration',platform,expected,replacements,carried or {},
        keep_source_body=True,reviewing=True)
    if rebuilt!=target:raise ValueError('Root bytes outside changed stored collections differ from source')
    return proof


def reorder(source,target,oid,kind,platform,expected,orders,*,reviewing=False):
    """Use compiler order with the original body outside the changed lists."""
    _,prior,_=groups(source,oid,kind,platform,expected.values())
    if any(prior.get(cls)!=old or set(old)!=set(new) or len(old)!=len(new) or old==new
           for cls,(old,new) in orders.items()):
        raise ValueError('Stored reorder differs from source native collection')
    body,_=edit_collections(source,target,oid,kind,platform,expected,
        {cls:new for cls,(_,new) in orders.items()},{},keep_source_body=True,reviewing=reviewing)
    if reviewing and body!=target:raise ValueError('Stored reorder changes native bytes outside the verified collections')
    return body


def restore_members(source,target,oid,kind,platform,expected,collections,*,reviewing=False):
    """Insert only checked source UUIDs into the compiler's ordered group."""
    return edit_collections(source,target,oid,kind,platform,expected,
        {cls:row['after'] for cls,row in collections.items()},
        {cls:row['omitted'] for cls,row in collections.items()},keep_source_body=False,reviewing=reviewing)


def preserve(source,compiled,oid,kind,platform,expected,*,classes=None):
    """Copy source group slices by class UUID after a constructor pruned names.

    expected is the coherent descriptor's child UUID -> class UUID map.
    Every other compiled byte is retained, including its lexical formatting.
    """
    extra=set(expected.values());old,prior,old_nodes=groups(source,oid,kind,platform,extra)
    new,current,new_nodes=groups(compiled,oid,kind,platform,extra)
    actual={child:cls for cls,children in prior.items() for child in children}
    if actual!=expected:raise ValueError('Source native collections differ from coherent child ownership')
    chosen=set(prior) if classes is None else set(classes)
    if (chosen&prior.keys())-current.keys():raise ValueError('Compiler omitted a source stored collection slot')
    if any(children for cls,children in current.items() if cls not in prior and (classes is None or cls in chosen)):
        raise ValueError('Compiler added an unverified stored collection')
    edits=[];proof={}
    for cls in sorted(chosen&prior.keys()):
        children=prior[cls]
        if not set(current[cls])<=set(children):raise ValueError('Compiler changed preserved child identities')
        left=old_nodes[cls];right=new_nodes[cls];raw=old[left.start:left.end]
        edits.append((right.start,right.end,raw));proof[cls]=dict(count=len(children),sha256=hashlib.sha256(raw.encode('utf-8')).hexdigest())
    result=splice(compiled,new,edits)
    _,final,_=groups(result,oid,kind,platform,extra)
    if any(final.get(cls)!=prior[cls] for cls in chosen&prior.keys()):raise ValueError('Preserved native collections differ after copying')
    return result,proof


def verify(source,target,oid,kind,platform,expected,*,classes=None):
    """Rebuild proof from both bodies; saved compilation flags are not evidence."""
    restored,proof=preserve(source,target,oid,kind,platform,expected,classes=classes)
    if restored!=target:raise ValueError('Preserved native collection bytes differ from source')
    return proof
