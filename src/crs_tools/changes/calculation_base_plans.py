"""Project a verified BaseCalculationTypes list for the stock CF/CFE codec."""
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_coverage
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


KIND = 'ChartOfCalculationTypes'
FOLDER = metadata_structure.folder(KIND)
FIELD = Q+'Properties/'+Q+'BaseCalculationTypes'


@dataclass(frozen=True)
class Declaration:
    name: str
    plans: tuple

    @property
    def path(self):
        return f'{FOLDER}/{self.name}.xml'


def native_list(raw, owner, platform):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    field=native_object_reader.declaration_reference_fields(documents,owner,KIND,platform)['BaseCalculationTypes']
    name=native_identity.common_identity(documents,owner)[2].value
    if not name.isidentifier():
        raise ValueError('Invalid native calculation plan identity: '+owner)
    plans = native_object_reader.metadata_reference_list_values(field)
    if native.ZERO in plans or len(set(plans)) != len(plans):
        raise ValueError('Invalid native base calculation plan identities: '+owner)
    return field, Declaration(name, plans)


def replace_list(raw, field, plans):
    ref_type = metadata_identifiers.value_type_id('MDObjectRef')
    values = [[native.atom('#', True), native.atom(ref_type), [native.atom(1), native.atom(oid)]] for oid in plans]
    row = native.render_native_text([native.atom(0), native.atom(len(plans)), *values])
    return splice(raw, raw.decode('utf-8-sig'), [(field.start,field.end,row)])


def registered_plans(records, root_id, platform):
    documents = native.Parser(records[root_id].decode('utf-8-sig')).documents()
    return set(native_configuration_reader.stored_collections(
        documents,root_id,platform,include_extension=True).get(metadata_identifiers.class_id(KIND), ()))


def export_projections(records, root_id, owners, platform):
    if not owners:
        return {}, {}
    registered=registered_plans(records,root_id,platform)
    candidates={}
    projections={}
    for owner in sorted(owners & registered):
        raw=records[owner]
        field,decl=native_list(raw,owner,platform)
        if len(decl.plans)>1 and set(decl.plans)<=registered:
            candidates[owner]=decl
            projections[owner]=replace_list(raw,field,decl.plans[:1])
    return candidates,projections


def xml_list(raw, owner, name):
    text=raw.decode('utf-8-sig')
    xml_compare.document(text)
    document,scopes=xml_namespaces.parse(text)
    node=export_coverage.declaration_node(document,owner,KIND,name)
    fields=node.findall(FIELD)
    if len(fields)>1:
        raise ValueError('Duplicate base calculation plan list: '+owner)
    if not fields:
        return document,scopes,None,()
    field,=fields
    if field.attrib or (field.text or '').strip():
        raise ValueError('Invalid base calculation plan list: '+owner)
    plans=[]
    for item in field:
        marker=item.get(xml_qnames.XSI+'type')
        value=(item.text or '').strip()
        kind,_,name=value.partition('.')
        if (item.tag!=compiled_graph.XR+'Item' or len(item) or (item.tail or '').strip()
                or set(item.attrib)!={xml_qnames.XSI+'type'} or not marker
                or xml_qnames.qname(marker,xml_namespaces.context(scopes,item))!=(xml_namespaces.READABLE,'MDObjectRef')
                or kind!=KIND or not name.isidentifier()):
            raise ValueError('Invalid base calculation plan reference: '+owner)
        plans.append(name)
    if len(set(plans))!=len(plans):
        raise ValueError('Duplicate base calculation plan reference: '+owner)
    return document,scopes,field,tuple(plans)


def restore_xml(files, entries, candidates, records, platform):
    """Restore the ordered identities using verified native and projected declarations."""
    recovered={}
    for owner,decl in candidates.items():
        names={}
        for plan in {owner,*decl.plans}:
            _,provider=native_list(records[plan],plan,platform)
            row=entries[plan]
            if (row['disposition']!='supported' or row['outputs']!=[provider.path] or row['part_count']!=1
                    or row['logical_name']!=plan or sum(provider.path in entry['outputs'] for entry in entries.values())!=1):
                raise ValueError('Projected CFE export omitted a base calculation plan: '+plan)
            export_coverage.declaration_node(ET.fromstring(files[provider.path]),plan,KIND,provider.name)
            names[plan]=provider.name
        ordered=tuple(names[plan] for plan in decl.plans)
        raw=files[decl.path]
        doc,scopes,field,projected=xml_list(raw,owner,decl.name)
        if projected!=ordered[:1]:
            raise ValueError('Projected base calculation list does not match the first native reference: '+owner)
        attrs=field[0].attrib
        for name in ordered[1:]:
            ET.SubElement(field,compiled_graph.XR+'Item',attrs).text=KIND+'.'+name
        recovered[owner]=(decl.path,xml_namespaces.render(doc,raw.decode('utf-8-sig'),scopes).encode('utf-8'))
    return recovered


def preparation_projections(files, include=(), *, original=None):
    """Resolve target XML names against declarations registered by the target root."""
    owners={}
    selected={}
    identities=set()
    for path in files:
        if not path.startswith(FOLDER+'/') or path.count('/')!=1 or not path.endswith('.xml'):
            continue
        name=path.removeprefix(FOLDER+'/').removesuffix('.xml')
        raw=files[path]
        document=ET.fromstring(raw)
        owner=native_identity.identifier(document[0].get('uuid',''))
        node=export_coverage.declaration_node(document,owner,KIND,name)
        if name in owners or owner in identities:
            raise ValueError('Duplicate calculation plan declaration: '+path)
        owners[name]=owner
        identities.add(owner)
        field=node.find(FIELD)
        project=owner in include or (field is not None and len(field)>1)
        if not project and original is not None and path in original:
            # The compiler can also lose the list when an edit reduces it to one plan.
            previous=original[path]
            if previous!=raw:
                prior=ET.fromstring(previous)[0].find(FIELD)
                project=prior is not None and len(prior)>1
        if project:
            if node.findtext(Q+'Properties/'+Q+'ObjectBelonging') not in (None,'Own'):
                raise ValueError('Base calculation list projection requires an own plan: '+path)
            selected[owner]=(name,path)
    projected={}
    xml={}
    registered=None
    for owner,(name,path) in selected.items():
        raw=files[path]
        doc,scopes,field,plans=xml_list(raw,owner,name)
        if registered is None:
            root,=ET.fromstring(files['Configuration.xml'])
            registered={item.text for item in root.findall(Q+'ChildObjects/'+Q+KIND)}
        if not {name,*plans}<=registered or not set(plans)<=owners.keys():
            raise ValueError('Base calculation plan is absent from the target configuration: '+owner)
        projected[owner]=Declaration(name,tuple(owners[plan] for plan in plans))
        if field is not None:
            field.clear()
        xml[path]=xml_namespaces.render(doc,raw.decode('utf-8-sig'),scopes).encode('utf-8')
    return projected,xml
