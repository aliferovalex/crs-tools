"""Verify scalar assignments to registered metadata objects."""
import compiled_graph
import configuration_export
import extension_properties
import native_collections
import native_configuration_reader
import native_metadata as native
import native_object_reader
import native_predefined_reader
from owner_declaration_export import xml_pairs


FIELDS={'Configuration':('DefaultLanguage','Language'), 'Document':('Numerator','DocumentNumerator'),
        'ChartOfAccounts':('ExtDimensionTypes','ChartOfCharacteristicTypes'), 'BusinessProcess':('Task','Task')}
TARGET_KINDS=frozenset(kind for _,kind in FIELDS.values())


def declared(record,*,field=None):
    if field is None:
        field,_=FIELDS[record['kind']]
    q=configuration_export.Q
    fields=record['node'].findall(q+'Properties/'+q+field)
    if len(fields)>1 or any(node.attrib or len(node) for node in fields):
        raise ValueError(f'Invalid extension {record["kind"]}.{field} declaration: {record["id"]}')
    return (fields[0].text or '') if fields else ''


def verify(record,inventory,body,platform):
    kind,owner=record['kind'],record['id']
    field,target_kind=FIELDS[kind]
    name=declared(record)
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    if kind=='Configuration':
        identity=native_configuration_reader.default_language_field(documents,owner,platform,include_extension=True)[0]
    elif kind=='ChartOfAccounts':
        _,limit,provider=native_predefined_reader.account_dimension_configuration(body,owner,platform)
        identity=native.val(provider)
        if limit and identity==native.ZERO:
            raise ValueError('Active subkonto requires a registered characteristic types chart: '+owner)
    elif kind=='BusinessProcess':
        if record['node'].findtext(configuration_export.Q+'Properties/'+configuration_export.Q+'ObjectBelonging')=='Adopted':
            import extension_property_states

            return extension_property_states.verify_assignments(record,inventory,body).get(field,native.ZERO)
        identity=native.val(native_object_reader.declaration_assignment_fields(documents,owner,kind)[field]).lower()
    else:
        identity=native_object_reader.assignment_references(documents,owner,kind,[field],platform)[field]
    if identity in (None,native.ZERO):
        if not name:
            return native.ZERO
    else:
        target=inventory.get(identity)
        root=owner if kind=='Configuration' else record['parent_id']
        if (target is not None and target['kind']==target_kind and target['parent_id']==root
                and name==target_kind+'.'+target['name']):
            return identity
    raise ValueError(f'Native extension {kind}.{field} differs from its registered declaration: {owner}')


def preserve_root(source,target,old,new,original,compiled,root,platform):
    root_facts=[compiled_graph.read(rows[root],rows,records,platform,include_extension=True)
                for rows,records in ((old,original),(new,compiled))]
    before,after=(facts.children for facts in root_facts)
    expected={child:cls for cls,children in before.items() for child in children}
    orders={cls:children for cls,children in after.items() if children!=before.get(cls,[])}
    orders.update((cls,[]) for cls in before.keys()-after.keys() if before[cls])
    language_before=verify(old[root],old,source,platform)
    language_after=verify(new[root],new,target,platform)
    language=None
    if language_before!=language_after:
        language=dict(before=None if language_before==native.ZERO else language_before,
                      after=None if language_after==native.ZERO else language_after)
    q=configuration_export.Q
    fields={}
    for field in ('Comment','Version'):
        values=[record['node'].findtext(q+'Properties/'+q+field,'') for record in (old[root],new[root])]
        if values[0]!=values[1]:
            fields[field]=dict(before=values[0],after=values[1])
    result,_=native_collections.transplant_root(source,target,root,platform,expected,orders,default_language=language,
                                               text_properties=fields,property_body=target,include_extension=True)
    return preserve_root_declaration(result,target,old[root]['node'],new[root]['node'],root,platform)


def preserve_root_declaration(source,target,before_xml,after_xml,root,platform):
    fields=extension_properties.root_scalar_edits(before_xml,after_xml)
    q=configuration_export.Q
    synonyms=[node.find(q+'Properties/'+q+'Synonym') for node in (before_xml,after_xml)]
    synonym_values=tuple(xml_pairs(node) if node is not None else () for node in synonyms)
    if not fields and synonym_values[0]==synonym_values[1]:
        return source
    old_text,new_text=(raw.decode('utf-8-sig') for raw in (source,target))
    old,new=(native.Parser(text).documents() for text in (old_text,new_text))
    edits=[]
    for field,(before,after) in fields.items():
        left=extension_properties.root_scalar_atoms(old,root,platform,field,before)
        right=extension_properties.root_scalar_atoms(new,root,platform,field,after)
        edits.extend(native_collections.scalar_edit(a,b,new_text) for a,b in zip(left,right))
    if synonym_values[0]!=synonym_values[1]:
        commons=(native_configuration_reader.structural_common_properties(docs,root,platform,include_extension=True)
                 for docs in (old,new))
        left,right=(extension_properties.verified_synonym(common,pairs,root)
                    for common,pairs in zip(commons,synonym_values))
        edits.append((left.start,left.end,new_text[right.start:right.end]))
    return native_collections.splice(source,old_text,edits)
