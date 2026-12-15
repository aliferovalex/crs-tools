"""Transfer whole verified stored collections without serializing properties."""
import hashlib
import compiled_graph
import metadata_structure
import native_configuration_reader,native_object_reader
import native_metadata as native


def groups(raw,oid,kind,platform,extra=(),*,include_extension=False):
    text=raw.decode('utf-8-sig');docs=native.Parser(text).documents()
    if len(docs)!=1:raise ValueError('Stored collection preservation requires one object definition')
    if kind=='Configuration':native_configuration_reader.structural_common_properties(docs,oid,platform,include_extension=include_extension)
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


def upgrade_legacy_common(common):
    """Project a verified revision-1 common declaration into revision 3."""
    return [
        (common[0].start, common[0].end, '3'),
        (common[1][0].start, common[1][0].end, '1'),
        (common[-1].end, common[-1].end, ','+native.ZERO+',0'),
    ]


def scalar_edit(old, new, text):
    """Copy the scalar token and preserve its original trailing whitespace."""
    old_end = old.end if old.quoted else old.start + len(native.val(old))
    new_end = new.end if new.quoted else new.start + len(native.val(new))
    return old.start, old_end, text[new.start:new_end]


def member_atoms(text,node):
    """Keep the original spelling of proven UUID atoms."""
    return {compiled_graph.identifier(native.val(atom)):text[atom.start:atom.end].rstrip() for atom in node[2:]}


def project_root_members(raw,oid,platform,available):
    """Limit a temporary export root to children with available native bodies."""
    return project_members(raw,oid,'Configuration',platform,available)


def project_members(raw,oid,kind,platform,available,*,classes=(),include_extension=False):
    """Project only stored UUID rows for a temporary compiler image."""
    text,prior,nodes=groups(raw,oid,kind,platform,classes,include_extension=include_extension)
    projected={cls:[child for child in children if child in available] for cls,children in prior.items()}
    edits=[]
    for cls,children in projected.items():
        if children==prior[cls]:continue
        node=nodes[cls]
        atoms=member_atoms(text,node)
        value='{'+','.join((cls,str(len(children)),*(atoms[child] for child in children)))+'}'
        edits.append((node.start,node.end,value))
    result=splice(raw,text,edits)
    if groups(result,oid,kind,platform,classes,include_extension=include_extension)[1]!=projected:
        raise ValueError('Scoped stored collections differ from the available native bodies')
    return result


def replace_members(raw, oid, kind, platform, expected, orders, compiled_members):
    """Replace proven registrations using UUIDs bound to the compiler result."""
    classes = set(expected.values()) | orders.keys()
    text, prior, nodes = groups(raw, oid, kind, platform, classes)
    if {child: cls for cls, children in prior.items() for child in children} != expected:
        raise ValueError('Native child registrations differ from the source descriptor: ' + oid)
    if orders.keys() - prior.keys():
        raise ValueError('Native owner has no required stored collection: ' + oid)
    edits = []
    for cls, children in orders.items():
        if len(children) != len(set(children)) or any(
                child not in prior[cls] and compiled_members.get(child) != cls for child in children):
            raise ValueError('Unverified UUID in target stored collection: ' + cls)
        if prior[cls] == children:
            continue
        node = nodes[cls]
        atoms = member_atoms(text, node)
        value = '{' + ','.join((cls, str(len(children)), *(atoms.get(child, child) for child in children))) + '}'
        edits.append((node.start, node.end, value))
    result = splice(raw, text, edits)
    if groups(result, oid, kind, platform, classes)[1] != prior | orders:
        raise ValueError('Final stored collections differ from the target order: ' + oid)
    return result


def transplant_root(source,compiled,oid,platform,expected,replacements,*,carried=None,default_roles=None,
                    default_language=None,text_properties=None,property_body=None,include_extension=False):
    """Replace only verified registration and root property fields."""
    updated, proof = edit_collections(source,compiled,oid,'Configuration',platform,expected,replacements,carried or {},
        keep_source_body=True,reviewing=False,include_extension=include_extension)
    if default_roles:
        body=property_body if default_roles.get('explicit') else compiled
        updated=transplant_default_roles(updated,body,oid,platform,default_roles)
    if default_language:
        updated=transplant_default_language(updated,property_body,oid,platform,default_language,include_extension=include_extension)
    if text_properties:
        updated=transplant_text_properties(updated,property_body,oid,platform,text_properties,compiler_projection=True,
                                           include_extension=include_extension)
    return updated, proof


def transplant_text_properties(source,target,oid,platform,plan,*,compiler_projection=False,include_extension=False):
    """Copy only verified quoted tokens from a compiler projection or packet."""
    original=source.decode('utf-8-sig')
    compiled=target.decode('utf-8-sig')
    fields=native_configuration_reader.text_property_fields
    before=fields(native.Parser(original).documents(),oid,platform,include_extension=include_extension)
    after=fields(native.Parser(compiled).documents(),oid,platform,compiler_projection=compiler_projection,
                 include_extension=include_extension)
    edits=[]
    normalize=native_configuration_reader.normalize_text_property
    for name,entry in plan.items():
        if (name not in before or name not in after
                or (normalize(native.val(before[name])),normalize(native.val(after[name])))!=(entry['before'],entry['after'])):
            raise ValueError('Native Configuration text property differs from the verified plan: '+name)
        edits.append(scalar_edit(before[name],after[name],compiled))
    return splice(source,original,edits)


def transplant_default_language(source,target,oid,platform,plan,*,include_extension=False):
    original=source.decode('utf-8-sig')
    compiled=target.decode('utf-8-sig')
    field=native_configuration_reader.default_language_field
    before,left=field(native.Parser(original).documents(),oid,platform,include_extension=include_extension)
    after,right=field(native.Parser(compiled).documents(),oid,platform,include_extension=include_extension)
    if (before,after)!=(plan['before'],plan['after']):
        raise ValueError('Native Configuration DefaultLanguage differs from the verified plan')
    return splice(source,original,[scalar_edit(left,right,compiled)])


def transplant_default_roles(source, target, oid, platform, plan, *, reviewing=False):
    """Use compiler entries for the changed positions and keep the original layout."""
    original = source.decode('utf-8-sig')
    compiled = target.decode('utf-8-sig')
    fields = native_configuration_reader.default_role_fields
    before, old_scalar, old_group = fields(native.Parser(original).documents(), oid, platform)
    actual, new_scalar, new_group = fields(native.Parser(compiled).documents(), oid, platform)
    after = tuple(plan['after'])
    if before != tuple(plan['before']):
        raise ValueError('Native Configuration DefaultRoles differs from the verified source')
    if plan.get('explicit'):
        if actual != after:
            raise ValueError('Native Configuration DefaultRoles differs from the verified explicit order')
        edits = [(old_group.start, old_group.end, compiled[new_group.start:new_group.end])]
    else:
        if len(before) != len(after):
            raise ValueError('Native Configuration DefaultRoles replacement changes its count')
        positions = [position for position, (left, right) in enumerate(zip(before, after)) if left != right]
        projected = tuple(after[position] for position in positions)
        if actual != (after if reviewing else projected):
            raise ValueError('Native Configuration DefaultRoles differs from the verified replacement order')
        old_rows, new_rows = old_group[2:], new_group[2:]
        replacement_rows = (new_rows[position] for position in positions) if reviewing else iter(new_rows)
        edits = [(old_rows[position].start, old_rows[position].end, compiled[row.start:row.end])
                 for position, row in zip(positions, replacement_rows)]
    if before[:1] != after[:1]:
        edits.append(scalar_edit(old_scalar, new_scalar, compiled))
    result = splice(source, original, edits)
    if native_configuration_reader.default_roles(native.Parser(result.decode('utf-8-sig')).documents(), oid, platform) != after:
        raise ValueError('Final native Configuration DefaultRoles differs from the plan')
    return result


def edit_collections(source,target,oid,kind,platform,expected,replacements,carried,*,keep_source_body,reviewing,include_extension=False):
    old,prior,old_nodes=groups(source,oid,kind,platform,expected.values(),include_extension=include_extension)
    actual={child:cls for cls,children in prior.items() for child in children}
    if actual!=expected:raise ValueError('Source native collections differ from coherent child ownership')
    if replacements.keys()-prior.keys():raise ValueError('Source owner lacks a requested stored collection slot')
    extra=set(expected.values())|replacements.keys()
    new,current,new_nodes=groups(target,oid,kind,platform,extra,include_extension=include_extension)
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
    _,final,_=groups(result,oid,kind,platform,extra,include_extension=include_extension)
    if final!=planned:raise ValueError('Final collections differ from requested UUID order')
    return result,proof


def verify_root_transplant(source,target,oid,platform,expected,replacements,*,carried=None,default_roles=None,
                           default_language=None,text_properties=None):
    """Rebuild from the authenticated source and reject bytes outside the plan."""
    rebuilt,proof=edit_collections(source,target,oid,'Configuration',platform,expected,replacements,carried or {},
        keep_source_body=True,reviewing=True)
    if default_roles:
        rebuilt = transplant_default_roles(rebuilt, target, oid, platform, default_roles, reviewing=True)
    if default_language:
        rebuilt=transplant_default_language(rebuilt,target,oid,platform,default_language)
    if text_properties:
        rebuilt=transplant_text_properties(rebuilt,target,oid,platform,text_properties)
    if rebuilt!=target:raise ValueError('Root bytes outside approved native fields differ from source')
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


def external_function_block(raw, oid, count):
    rule = next(row['native'] for row in metadata_structure.profile('ExternalDataSource')['collections']
                if row['xml_name'] == 'Function')
    slot, = rule['path']
    text = raw.decode('utf-8-sig')
    record, = native.Parser(text).documents()
    compiled_graph.common_identity(record, oid)
    if (len(record) != 6 or native.val(record[0]) != '1' or native.val(record[1][0]) != '2'
            or native.val(record[2]) != '3'):
        raise ValueError('Unsupported native external data source layout')
    node = record[slot]
    if (not isinstance(node, list) or len(node) != count + 2
            or [native.val(value) for value in node[:2]] != [rule['collection_id'], str(count)]):
        raise ValueError('External data source function block differs from the verified declaration')
    return text, node


def external_function_bytes(raw, oid, functions):
    text, block = external_function_block(raw, oid, len(functions))
    for (identity, name), entry in zip(functions, block[2:]):
        compiled_graph.common_identity(entry, identity, name)
    return text[block.start:block.end]


def external_function_proof(preserved, functions):
    return dict(count=len(functions), sha256=hashlib.sha256(preserved.encode('utf-8')).hexdigest())


def describe_external_functions(raw, oid, functions, *, rebind=()):
    preserved = external_function_bytes(raw, oid, functions)
    if rebind and compiled_graph.atoms(native.Parser(preserved).documents()) & rebind:
        return None
    return dict(members=functions, **external_function_proof(preserved, functions))


def external_function_signature(row):
    return dict(count=row['count'], sha256=row['sha256'])


def verify_external_descriptor(oid, row, descriptor):
    import native_streams

    if not {identity for identity, _ in row['members']} <= native_streams.identities(descriptor):
        raise ValueError('External data source functions are absent from its native descriptor: ' + oid)


def verify_external_functions(raw, oid, functions, proof):
    if external_function_proof(external_function_bytes(raw, oid, functions), functions) != proof:
        raise ValueError('External data source function block differs from its verified source bytes')


def read_external_function_donor(donor, root, platform, members):
    """Bind the compiled function collections to their registered native owners."""
    import cf_records
    import metadata_identifiers

    bodies = cf_records.read_records(donor, members.keys() | {'root',root})
    cf_records.require_resource_root(bodies['root'],root)
    cls = metadata_identifiers.class_id('ExternalDataSource')
    _, registrations, _ = groups(bodies[root],root,'Configuration',platform,{cls})
    if not members.keys() <= set(registrations.get(cls,())):
        raise ValueError('resource_cf did not register a selected external data source')
    for oid, functions in members.items():
        external_function_bytes(bodies[oid],oid,functions)
    return {oid:bodies[oid] for oid in members}


def preserve_external_functions(source, compiled, oid, functions):
    """Copy a verified inline collection into an independently compiled body."""
    preserved = external_function_bytes(source, oid, functions)
    return install_external_functions(compiled, oid, functions, preserved)


def install_external_functions(compiled, oid, functions, preserved):
    """Install a verified function collection into the stock owner body."""
    after, empty = external_function_block(compiled, oid, 0)
    result = splice(compiled, after, [(empty.start, empty.end, preserved)])
    proof = external_function_proof(preserved, functions)
    verify_external_functions(result, oid, functions, proof)
    return result, proof
