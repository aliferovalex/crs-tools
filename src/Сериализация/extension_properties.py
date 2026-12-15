"""Verify whole extension declarations against their compiled body changes."""
import re
from xml.etree import ElementTree as ET

import common_attribute_references
import compiled_graph
import extension_adopted_type
import extension_member_types
import export_coverage
from metadata_references import enum_values
import metadata_structure
import native_commands
import native_configuration_reader as configuration
import native_features
import native_form_roles
import native_inline
import native_metadata as native
import native_object_profiles
import native_object_reader
import native_picture
import native_streams
import native_tabular
import owner_declaration_export as presentations
import xml_compare
import xml_namespaces
import xml_qnames


Q = export_coverage.Q
XR = export_coverage.XR
INLINE_DATA_OWNERS = {'Catalog','Document','DataProcessor','Report','InformationRegister','AccumulationRegister',
                      'AccountingRegister','CalculationRegister','BusinessProcess','ExchangePlan','Task'}
REGISTER_FIELD_OWNERS={'InformationRegister','AccumulationRegister','AccountingRegister','CalculationRegister'}
REGISTER_FIELDS=('Attribute','Dimension','Resource')
ADOPTED_INLINE_DATA_COLLECTIONS = {
    **dict.fromkeys(REGISTER_FIELD_OWNERS,REGISTER_FIELDS),
    'BusinessProcess': ('Attribute','TabularSection'),
    'Catalog': ('Attribute','TabularSection'),
    'DataProcessor': ('Attribute','TabularSection'),
    'Document': ('Attribute','TabularSection'),
    'Enum': ('EnumValue',),
    'ExchangePlan': ('Attribute','TabularSection'),
    'IntegrationService': ('IntegrationServiceChannel',),
    'Report': ('Attribute','TabularSection'),
    'Task': ('Attribute','TabularSection','AddressingAttribute'),
}
STRUCTURED_DATA_OWNERS = {'Enum','ExternalDataSource','HTTPService','IntegrationService','Recalculation','Task','WebService'}
STRING_PROPERTY_OWNERS = (STRUCTURED_DATA_OWNERS - {'Enum'}) | {'WSReference'}
METHOD_HANDLER_OWNERS = native_object_reader.METHOD_HANDLER_LAYOUTS.keys()
TABULAR_DATA_OWNERS = frozenset(native_tabular.kinds())
DOCUMENT_DATA_OWNERS = frozenset(metadata_structure.profile(kind)['runtime_name']
                                 for kind in native_object_reader.DOCUMENT_COLLECTION_CHILDREN)
COMMAND_DATA_OWNERS = frozenset(native_commands.owner_profiles().values())
DATA_OWNERS = INLINE_DATA_OWNERS|STRUCTURED_DATA_OWNERS|TABULAR_DATA_OWNERS|DOCUMENT_DATA_OWNERS|COMMAND_DATA_OWNERS
DATA_XML_OWNERS = frozenset(metadata_structure.xml_name(kind) for kind in DATA_OWNERS)
ROOT_SCALARS = {
    'NamePrefix': ((configuration.PROPERTY_SLOTS['NamePrefix'],), None),
    'Vendor': ((configuration.PROPERTY_SLOTS['Vendor'],), None),
    'ConfigurationExtensionPurpose': ((44,), {'Patch': '0', 'Customization': '1', 'AddOn': '2'}),
    'ConfigurationExtensionCompatibilityMode': ((26,43), {}),
    'DefaultRunMode': ((21,), {'OrdinaryApplication': '0', 'ManagedApplication': '1', 'Auto': '2'}),
    'KeepMappingToExtendedConfigurationObjectsByIDs': ((49,), {'false': '0', 'true': '1'}),
}
COMPATIBILITY_MODE = 'ConfigurationExtensionCompatibilityMode'


def data_collections(kind):
    if kind not in DATA_OWNERS and kind not in DATA_XML_OWNERS:
        return ()
    profile=metadata_structure.profile(kind)
    kind=profile['runtime_name']
    collections={'Attribute','Dimension','Resource'} if kind in INLINE_DATA_OWNERS else set()
    if kind in TABULAR_DATA_OWNERS:
        collections.add('TabularSection')
    if kind in DOCUMENT_DATA_OWNERS:
        collections.add(native_object_reader.DOCUMENT_COLLECTION_CHILDREN[profile['xml_name']])
    if kind in COMMAND_DATA_OWNERS:
        collections.add('Command')
    if kind in STRUCTURED_DATA_OWNERS:
        collections.update(native_object_profiles.layout(kind)['structured_collections'])
    return tuple(rule['xml_name'] for rule in profile['collections']
                 if rule['storage']=='inline_xml' and rule['xml_name'] in collections)


def data_layout(kind,platform):
    if metadata_structure.xml_name(kind) in native_object_reader.DOCUMENT_COLLECTION_CHILDREN:
        return {}
    layout=native_object_profiles.layout(kind,platform)
    if kind in TABULAR_DATA_OWNERS:
        tabular=native_tabular.layout(kind)
        layout['tabular_collections']={'TabularSection':dict(slot=tabular.get('slot',5),class_id=tabular['collection_id'])}
    return layout


def declaration(raw, oid, kind, name):
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe extension XML declaration')
    root, scopes = xml_namespaces.parse(text)
    xml_kind = native_streams.family(kind) if kind.endswith('Form') else metadata_structure.xml_name(kind)
    node = export_coverage.declaration_node(root, oid, xml_kind, name)
    return root, scopes, node


def literal_style_color(node,scopes):
    value=node.find(Q+'Properties/'+Q+'Value')
    if node.findtext(Q+'Properties/'+Q+'Type')!='Color' or value is None or len(value) or set(value.attrib)!={xml_qnames.XSI+'type'}:
        return None
    family=xml_qnames.qname(value.get(xml_qnames.XSI+'type'),xml_namespaces.context(scopes,value))
    text=value.text or ''
    return text if family==('http://v8.1c.ru/8.1/data/ui','Color') and re.fullmatch(r'#[0-9a-fA-F]{6}',text) else None


def declared_commands(definition):
    return [(compiled_graph.identifier(node.get('uuid','')),node.findtext(Q+'Properties/'+Q+'Name'))
            for node in definition.findall(Q+'ChildObjects/'+Q+'Command')]


def enum_redirects(old,new):
    redirects={}
    ownership=Q+'Properties/'+Q+'ObjectBelonging'
    for oid in old.keys() & new.keys():
        left,right=old[oid],new[oid]
        if (left['kind']!='Enum' or right['kind']!='Enum' or left['name']!=right['name']
                or any(row['node'].findtext(ownership) not in (None,'Own') for row in (left,right))):
            continue
        name=right['name']
        prior,next_value=({value_name:identity for identity,value_name in enum_values(record['node'])}
                          for record in (left,right))
        type_alias='cfg:EnumRef.'+name
        left_type=compiled_graph.generated_type_aliases(left).get(type_alias)
        right_type=compiled_graph.generated_type_aliases(right).get(type_alias)
        if left_type and left_type==right_type:
            redirects.update((f'Enum.{name}.EnumValue.{value}',((left_type,prior[value]),next_value[value]))
                             for value in prior.keys() & next_value.keys() if prior[value]!=next_value[value])
    return redirects


def inline_features(definition,collections):
    return tuple(compiled_graph.identifier(node.get('uuid')) for kind in collections
                 for child in definition.findall(Q+'ChildObjects/'+Q+kind)
                 for node in child.iter() if 'uuid' in node.attrib)


def editable_inline_data(kind,before,after):
    """Select the collections whose declarations can change in a retained owner."""
    groups=data_collections(kind)
    belonging=Q+'Properties/'+Q+'ObjectBelonging'
    if all(node.findtext(belonging) in (None,'Own') for node in (before,after)):
        return groups
    binding=Q+'Properties/'+Q+'ExtendedConfigurationObject'
    allowed=ADOPTED_INLINE_DATA_COLLECTIONS.get(kind,())
    if (not allowed or not all(node.findtext(belonging)=='Adopted' for node in (before,after))
            or not before.findtext(binding) or before.findtext(binding)!=after.findtext(binding)):
        return ()
    return tuple(group for group in groups if group in allowed)


def retained_adopted_rows(before,after,source_scopes,target_scopes,groups):
    """Identify native rows or table shells that must survive inline data changes."""
    belonging=Q+'Properties/'+Q+'ObjectBelonging'
    if not groups or before.findtext(belonging)!='Adopted':
        return {}
    registration_changes=before.tag.removeprefix(Q) in REGISTER_FIELD_OWNERS
    return {group:entries for group in groups
            if (entries:=retained_adopted_entries(
                before,after,source_scopes,target_scopes,group,registration_changes=registration_changes))}


def retained_adopted_entries(before,after,source_scopes,target_scopes,group,*,registration_changes=False):
    belonging=Q+'Properties/'+Q+'ObjectBelonging'
    original,target=({compiled_graph.identifier(child.get('uuid')):child
                      for child in owner.findall(Q+'ChildObjects/'+Q+group)} for owner in (before,after))
    old,new=(
        {oid:child for oid,child in entries.items()
         if any(item.findtext(belonging) not in (None,'Own') for item in child.iter() if 'uuid' in item.attrib)}
        for entries in (original,target))
    error='Adopted inline declarations must be retained for own data changes: '+group
    if old.keys()!=new.keys():
        if not registration_changes or (old.keys()^new.keys()) & (original.keys()&target.keys()):
            raise ValueError(error)
    retained={}
    for key,left in old.items():
        if key not in new:
            continue
        right=new[key]
        prior,next_value=(xml_compare.canonical(node,scopes) for node,scopes in
                          ((left,source_scopes),(right,target_scopes)))
        if prior==next_value:
            retained[key]=None
            continue
        if group!='TabularSection' or any(node.findtext(belonging)!='Adopted' for node in (left,right)):
            raise ValueError(error)
        for node,value in ((left,prior),(right,next_value)):
            collections=node.findall(Q+'ChildObjects')
            if (len(collections)!=1 or collections[0].attrib or (collections[0].text or '').strip()
                    or (collections[0].tail or '').strip() or any(child.tag!=Q+'Attribute' for child in collections[0])):
                raise ValueError(error)
            value[3]=[child for child in value[3] if child[0][0]!=Q+'ChildObjects']
        if prior!=next_value:
            raise ValueError(error)
        retained[key]=retained_adopted_entries(left,right,source_scopes,target_scopes,'Attribute')
    return retained


def changed_data(kind,before,after,source_scopes,target_scopes,*,groups=None):
    return tuple(name for name in (data_collections(kind) if groups is None else groups)
        if [xml_compare.canonical(node,source_scopes)
        for node in before.findall(Q+'ChildObjects/'+Q+name)]!=[xml_compare.canonical(node,target_scopes)
        for node in after.findall(Q+'ChildObjects/'+Q+name)])


def project_own_inline_rows(definition,groups,retained):
    """Keep only compilable rows in the temporary own declaration."""
    entries=[]
    for group in groups:
        retained_rows=retained.get(group,{})
        for entry in definition.findall(Q+'ChildObjects/'+Q+group):
            identity=compiled_graph.identifier(entry.get('uuid'))
            if identity not in retained_rows:
                entries.append(entry)
                continue
            retained_columns=retained_rows[identity]
            if retained_columns is None:
                continue
            properties=entry.find(Q+'Properties')
            for field in ('ObjectBelonging','ExtendedConfigurationObject'):
                properties.remove(properties.find(Q+field))
            # The compiler needs an own table header, which is discarded after compilation.
            for field,value in (('FillChecking','DontCheck'),('LineNumberLength','9')):
                if properties.find(Q+field) is None:
                    ET.SubElement(properties,Q+field).text=value
            columns=entry.find(Q+'ChildObjects')
            columns[:]=[column for column in columns if compiled_graph.identifier(column.get('uuid')) not in retained_columns]
            entries.append(entry)
    return entries


def changed_reference_fields(kind,before,after,source_scopes,target_scopes):
    return {name for name in native_object_reader.DECLARATION_REFERENCE_SLOTS.get(kind,{})
            if [xml_compare.canonical(node,source_scopes) for node in before.findall(Q+'Properties/'+Q+name)]
            != [xml_compare.canonical(node,target_scopes) for node in after.findall(Q+'Properties/'+Q+name)]}


def project_adopted_inline_data(before,after,oid,kind,name,platform):
    """Omit retained structured rows from the standalone compiler input."""
    structured=data_layout(kind,platform).get('structured_collections',{})
    if not structured:
        return after
    ((_,left_scopes,left),(root,right_scopes,right))=(
        declaration(raw,oid,kind,name) for raw in (before,after))
    eligible=editable_inline_data(kind,left,right)
    groups=changed_data(kind,left,right,left_scopes,right_scopes,groups=tuple(
        group for group in eligible if group in structured))
    retained=retained_adopted_rows(left,right,left_scopes,right_scopes,groups)
    if not retained:
        return after
    omitted={child for group,entries in retained.items() for child in right.findall(Q+'ChildObjects/'+Q+group)
             if compiled_graph.identifier(child.get('uuid')) in entries}
    return omit_child_objects(after,root,right.find(Q+'ChildObjects'),omitted)


def omit_child_objects(raw,root,children,omitted):
    """Omit selected entries while retaining the surrounding XML."""
    if not omitted:
        return raw
    if (children is not None and omitted==set(children) and not children.attrib
            and not (children.text or '').strip() and all(not (child.tail or '').strip() for child in omitted)):
        # The compiler compares its export byte-for-byte, including the empty collection.
        start,end=xml_compare.element_spans(raw,root,{children})[children]
        opening=xml_compare.XML_START_TAG.match(raw,start).group()
        return raw[:start]+opening[:-1].rstrip()+b'/>'+raw[end:]
    for start,end in sorted(xml_compare.element_spans(raw,root,omitted).values(),reverse=True):
        raw=raw[:start]+raw[end:]
    return raw


def verified_data_collections(documents,groups,expected,layout,oid,kind):
    """Validate native collection shapes and compare identities when a declaration is available."""
    xml_kind=metadata_structure.xml_name(kind)
    if xml_kind in native_object_reader.DOCUMENT_COLLECTION_CHILDREN:
        _,group,rows=native_object_reader.document_collection_rows(documents,oid,xml_kind)
        if expected is not None and tuple(rows)!=expected:
            raise ValueError('Native extension inline data order or identities differ from the whole declaration: '+oid)
        return {name:group for name in groups}
    supported=set(data_collections(kind))
    inline={name:rule for name,rule in layout.get('inline_collections',{}).items() if name in supported}
    tabular={name:rule for name,rule in layout.get('tabular_collections',{}).items() if name in supported}
    commands={name:rule for name,rule in layout.get('command_collections',{}).items() if name in supported}
    structured={name:rule for name,rule in layout.get('structured_collections',{}).items() if name in supported}
    try:
        body,=documents
        observed=native_features.features(body,dict(inline_collections=inline,tabular_collections=tabular,
                                                    command_collections=commands,structured_collections=structured))
    except (ValueError,TypeError,IndexError,AttributeError):
        raise ValueError('Unsupported native extension inline data layout: '+oid) from None
    if expected is not None and (set(observed)!=set(expected) or len(observed)!=len(expected)):
        raise ValueError('Native extension inline data identities differ from the whole declaration: '+oid)
    if expected is not None and structured.keys()==supported and tuple(observed)!=expected:
        raise ValueError('Native extension inline data order differs from the whole declaration: '+oid)
    template=None
    result={}
    for name in groups:
        if name in structured:
            rule=structured[name]
            row=native_inline.at(body,rule.get('path',[rule.get('slot')]))
            if not all(native_object_reader.plain_token(token) for token in row[:2]):
                raise ValueError('Invalid native extension inline data collection: '+name+' '+oid)
            result[name]=row
            continue
        rule=inline.get(name) or tabular.get(name) or commands.get(name)
        if rule is None:
            raise ValueError('Missing native extension inline data collection: '+name+' '+oid)
        slot=rule['slot']
        class_id=rule.get('class_id')
        if class_id is None:
            if template is None:
                template=native.Parser(layout['template']).documents()[0]
            class_id=native.val(template[slot][0])
        row=body[slot]
        if (len(row)<2 or not all(native_object_reader.plain_token(token) for token in row[:2])
                or native.val(row[0])!=class_id or native.val(row[1])!=str(len(row)-2)):
            raise ValueError('Invalid native extension inline data collection: '+name+' '+oid)
        result[name]=row
    return result


def retained_native_rows(row,group,identities,rule=None):
    retained={}
    for entry in row[2:]:
        identity=native_features.data_entry_uuid(entry,group,rule)
        if identity in identities:
            retained[identity]=entry
    if retained.keys()!=identities:
        raise ValueError('Missing retained adopted native rows: '+group)
    return retained


def mask_data_collections(documents,groups,expected,layout,oid,kind,retained=None):
    for group,row in verified_data_collections(documents,groups,expected,layout,oid,kind).items():
        rule=layout.get('structured_collections',{}).get(group)
        row[1:]=masked_adopted_rows(row,group,(retained or {}).get(group,{}),rule)


def masked_adopted_rows(row,group,retained,rule=None):
    kept=[]
    if retained:
        for oid,entry in retained_native_rows(row,group,retained.keys(),rule).items():
            children=retained[oid]
            if children is not None:
                attributes=native_tabular.attribute_row(entry)
                entry=[*entry[:2],[attributes[0],*masked_adopted_rows(attributes,'Attribute',children)]]
            kept.append(entry)
    return [native.atom(len(kept)),*kept]


def merge_adopted_rows(source,target,group,retained,rule=None,*,order=None,column_orders=None):
    if not retained:
        return target[1:]
    previous=retained_native_rows(source,group,retained.keys(),rule)
    compiled={native_features.data_entry_uuid(entry,group,rule):entry for entry in target[2:]}
    if order is None:
        order=compiled
    elif set(order)!=compiled.keys()|previous.keys() or len(set(order))!=len(order):
        raise ValueError('Compiled adopted collection differs from target identities: '+group)
    entries=[]
    for key in order:
        entry=compiled.get(key)
        if key in previous:
            old=previous[key]
            children=retained[key]
            if children is None:
                entry=old
            else:
                if entry is None:
                    raise ValueError('Compiled CFE omitted a table with edited own columns: '+key)
                attributes=native_tabular.attribute_row(old)
                updated=native_tabular.attribute_row(entry)
                if native.val(attributes[0])!=native.val(updated[0]):
                    raise ValueError('Compiled adopted tabular section changed its attribute collection: '+key)
                column_order=column_orders.get(key) if column_orders else None
                entry=[*old[:2],[attributes[0],*merge_adopted_rows(attributes,updated,'Attribute',children,order=column_order)]]
        entries.append(entry)
    return [native.atom(len(entries)),*entries]


def install_adopted_inline_data(source_body,compiled_body,before,after,oid,kind,name,platform,*,compiled_xml,
                                compiled_own=False,required=True,keep_compiled_owner=False):
    """Merge verified child rows while retaining the selected owner body."""
    ((_,left_scopes,left),(_,right_scopes,right))=(declaration(raw,oid,kind,name) for raw in (before,after))
    eligible=editable_inline_data(kind,left,right)
    groups=eligible if keep_compiled_owner else changed_data(kind,left,right,left_scopes,right_scopes,groups=eligible)
    if not groups:
        if required:
            raise ValueError('Missing adopted inline data change: '+oid)
        return source_body
    retained=retained_adopted_rows(left,right,left_scopes,right_scopes,groups)
    compiled=tuple(native.Parser(raw.decode('utf-8-sig')).documents() for raw in (source_body,compiled_body))
    register=kind in REGISTER_FIELD_OWNERS
    render_body=native.matching_body_writer(source_body,compiled[0]) if register else native.text_bytes
    binding=left.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')
    original_binding,compiled_binding=(native_object_reader.extension_registration_target(
        compiled_graph.common_identity(body,oid,name)) for body in compiled)
    if original_binding!=binding or compiled_binding not in ((None,native.ZERO) if compiled_own else (binding,)):
        raise ValueError('Compiled inline data changed the adoption binding: '+oid)
    layout=data_layout(kind,platform)
    _,_,compiled_node=declaration(compiled_xml,oid,kind,name)
    left_rows,right_rows=(verified_data_collections(body,groups,inline_features(node,data_collections(kind)),layout,oid,kind)
                         for body,node in zip(compiled,(left,compiled_node)))
    output_rows=right_rows if keep_compiled_owner else left_rows
    projected=compiled_xml!=after
    for group in groups:
        rule=layout.get('structured_collections',{}).get(group)
        entries=right.findall(Q+'ChildObjects/'+Q+group)
        keep=retained.get(group,{})
        order=(tuple(compiled_graph.identifier(child.get('uuid')) for child in entries)
               if register or compiled_own or projected and rule else None)
        column_orders=None
        if compiled_own and group=='TabularSection':
            column_orders={compiled_graph.identifier(table.get('uuid')):inline_features(table,('Attribute',)) for table in entries}
        output_rows[group][1:]=merge_adopted_rows(left_rows[group],right_rows[group],group,keep,rule,
                                                 order=order,column_orders=column_orders)
        if register:
            from extension_property_states import restore_inherited_register_rows

            restore_inherited_register_rows(output_rows[group][2:],entries,layout['register_adoption'],group,oid,
                                            retained=keep)
    return render_body(compiled[1] if keep_compiled_owner else compiled[0])


def verify_enum_values(documents, expected, layout, oid):
    rule=layout['structured_collections']['EnumValue']
    template=native.Parser(layout['template']).documents()[0]
    try:
        body,=documents
        values=native_inline.entries(body,rule)
        if len(body)!=len(template) or not all(
                native_object_reader.plain_token(token) for token in body[rule['slot']][:2]):
            raise ValueError('Invalid native extension Enum values')
        observed=[(native_object_reader.common_identity_uuid(entry[0][1]),native.val(entry[0][1][2]))
                  for entry in values]
    except (ValueError,TypeError,IndexError,AttributeError):
        raise ValueError('Unsupported native extension Enum values: '+oid) from None
    if observed!=expected:
        raise ValueError('Native extension Enum value order or names differ from the verified XML: '+oid)


COMMON_PROPERTY_SLOTS={'Synonym':3,'Comment':4}
LOCALIZED_FIELDS={'Synonym','ToolTip',*presentations.PRESENTATIONS}
OWN_PROPERTY_PROFILES={'Subsystem','CommonCommand','CommandGroup'}


def _property_change(before,after,field):
    path=Q+'Properties/'+Q+field
    original,target=(definition.findall(path) for definition in (before,after))
    if len(original)!=1 or len(target)!=1:
        return None
    original,target=original[0],target[0]
    if field in LOCALIZED_FIELDS:
        if any(part.attrib for node in (original,target) for part in node.iter()):
            return None
        old,new=(presentations.xml_pairs(node) for node in (original,target))
    else:
        if field!='Value' and any(element.attrib or len(element) for element in (original,target)):
            return None
        old,new=(node.text or '' for node in (original,target))
    return (original,target,old,new) if old!=new else None


def transfer_common_properties(retained,compiled,before_xml,after_xml,oid,kind,name):
    """Keep the compiled form of reviewed common properties in a retained body."""
    before,after=(declaration(raw,oid,kind,name)[2] for raw in (before_xml,after_xml))
    slots={field:slot for field,slot in COMMON_PROPERTY_SLOTS.items() if _property_change(before,after,field)}
    if not slots:
        return retained
    target,donor=(native.Parser(raw.decode('utf-8-sig')).documents() for raw in (retained,compiled))
    render_body=native.matching_body_writer(retained,target)
    common,updated=(compiled_graph.common_identity(body,oid,name) for body in (target,donor))
    for field,slot in slots.items():
        if min(len(common),len(updated))<=slot:
            raise ValueError(f'Unsupported extension {field} layout: {oid}')
        common[slot]=updated[slot]
    return render_body(target)


def changes(before_xml, after_xml, oid, name, kind, fields, collections=(), *, masked_fields=(), assignments=None,
            verified_resource_states=False):
    before_root, before_scopes, before = declaration(before_xml, oid, kind, name)
    after_root, after_scopes, after = declaration(after_xml, oid, kind, name)
    values=None
    data_groups=()
    data_features=None
    commands=None
    retained={}
    own=all(definition.findtext(Q+'Properties/'+Q+'ObjectBelonging') in (None,'Own') for definition in (before,after))
    if kind in DATA_OWNERS:
        eligible=editable_inline_data(kind,before,after)
        data_groups=changed_data(kind,before,after,before_scopes,after_scopes,groups=eligible)
        retained=retained_adopted_rows(before,after,before_scopes,after_scopes,data_groups)
        if data_groups or kind=='Enum' and own:
            data_features=tuple(inline_features(definition,data_collections(kind)) for definition in (before,after))
            collections=(*collections,*data_groups)
        if 'Command' in data_groups:
            commands=tuple(declared_commands(definition) for definition in (before,after))
    if kind=='Enum' and (own or 'EnumValue' in data_groups):
        values=tuple(enum_values(definition) for definition in (before,after))
        if any(len({key for key,_ in pairs})!=len(pairs) for pairs in values):
            raise ValueError('Duplicate extension Enum value identity: '+oid)
    fields = COMMON_PROPERTY_SLOTS.keys()|set(fields)
    if kind=='ChartOfAccounts' and not own:
        fields.discard('MaxExtDimensionCount')
    if kind == 'Configuration':
        fields.add('Version')
    if kind=='StyleItem':
        fields.add('Value')
    if masked_fields:
        for definition in (before,after):
            props=definition.find(Q+'Properties')
            for name in masked_fields:
                if (definition.tag.removeprefix(Q) in extension_adopted_type.TYPE_OWNERS and name in {'Type','DataSeparation'}
                        and props.findtext(Q+'ObjectBelonging')=='Adopted'):
                    extension_adopted_type.mask_xml(definition,name)
                else:
                    props.remove(props.find(Q+name))
    if collections:
        tags={Q+collection for collection in collections}
        for definition in (before,after):
            children=definition.find(Q+'ChildObjects')
            if children is not None:
                for node in list(children):
                    if node.tag in tags:
                        children.remove(node)
                if not len(children) and children.text is not None and not children.text.strip():
                    children.text=None
    edits = {}
    for field in sorted(fields):
        if field=='Value' and not (literal_style_color(before,before_scopes) and literal_style_color(after,after_scopes)):
            continue
        if change:=_property_change(before,after,field):
            original,target,old,new=change
            edits[field]=old,new
            if field in LOCALIZED_FIELDS:
                target[:]=list(original)
            target.text=original.text
    for field,pair in (assignments or {}).items():
        if pair[0]!=pair[1]:
            edits.setdefault(field,pair)
            path=Q+'Properties/'+Q+field
            if before.find(path) is None or after.find(path) is None:
                for definition in (before,after):
                    props=definition.find(Q+'Properties')
                    node=props.find(Q+field)
                    if node is not None:
                        props.remove(node)
    metadata_collections=xml_compare.known_version(before_root) and xml_compare.known_version(after_root)
    if (not edits and not collections and not masked_fields and not verified_resource_states
            or xml_compare.canonical(before_root,before_scopes,metadata_collections=metadata_collections)
            !=xml_compare.canonical(after_root,after_scopes,metadata_collections=metadata_collections)):
        raise ValueError('Extension declaration changes require graph reconciliation: '+oid)
    return before, edits, values, data_groups, data_features, commands, retained


def configuration_version_atom(documents, oid, platform):
    props = configuration.retained_properties(documents,oid,include_extension=True)
    if props is None:
        props = configuration.configuration_properties(documents,platform)
    return props[configuration.PROPERTY_SLOTS['Version']]


def compatibility_number(value):
    match=re.fullmatch(r'Version8_(0|[1-9][0-9]?)_(0|[1-9][0-9]?)',value)
    if not match:
        raise ValueError('Invalid extension ConfigurationExtensionCompatibilityMode')
    minor,release=map(int,match.groups())
    return 80000+minor*100+release


def root_scalar_atoms(documents, oid, platform, name, value):
    slots, mapping = ROOT_SCALARS[name]
    props = configuration.reference_properties(documents, oid, platform, include_extension=True)
    if name==COMPATIBILITY_MODE:
        expected=str(compatibility_number(value))
    else:
        expected=value if mapping is None else mapping.get(value)
    atoms=tuple(props[slot] for slot in slots if slot<len(props))
    if (expected is None or len(atoms)!=len(slots) or any(not isinstance(atom,native.Atom)
            or atom.quoted!=(mapping is None)
            or configuration.normalize_text_property(atom.value)!=configuration.normalize_text_property(expected)
            for atom in atoms)):
        raise ValueError('Compiled extension root differs from the declared '+name+': '+oid)
    return atoms


def root_scalar_edits(before, after):
    edits={}
    for name in ROOT_SCALARS:
        values=[node.findtext(Q+'Properties/'+Q+name) for node in (before,after)]
        if values[0]!=values[1]:
            edits[name]=tuple(value or '' for value in values)
    return edits


def verified_synonym(common, expected, oid):
    slot=COMMON_PROPERTY_SLOTS['Synonym']
    if len(common)<=slot or presentations.pairs(common[slot])!=expected:
        raise ValueError('Compiled extension body differs from the declared Synonym: '+oid)
    return common[slot]


def mask_registration(node,collection):
    if not isinstance(node,list):
        return
    if node and isinstance(node[0],native.Atom) and native.val(node[0])==collection:
        node[1:]=[native.atom(0)]
        return
    for child in node:
        mask_registration(child,collection)


def preserve_report_layout(old_body, new_body, definition, oid):
    """Keep the verified empty 8.5 auxiliary variant form slot on an existing report."""
    role='AuxiliaryVariantForm'
    texts=(old_body.decode('utf-8-sig'),new_body.decode('utf-8-sig'))
    old,new=(native.Parser(text).documents() for text in texts)
    layout=native_form_roles.report_variant_layout(old,new)
    if layout is None:
        return None
    previous,target,slot=layout
    source_marker,target_marker=previous[0],target[0]
    _,_,node=declaration(definition,oid,'Report',None)
    properties=Q+'Properties/'
    fields=node.findall(properties+Q+role)
    old_common=compiled_graph.common_identity(old,oid)
    new_common=compiled_graph.common_identity(new,oid,node.findtext(properties+Q+'Name'))
    empty=(len(fields)==1 and not fields[0].attrib and not len(fields[0]) and not (fields[0].text or '').strip())
    if not fields and node.findtext(properties+Q+'ObjectBelonging')=='Adopted':
        binding=node.findtext(properties+Q+'ExtendedConfigurationObject')
        empty=bool(binding) and all(native_object_reader.extension_registration_target(common)==binding
                                    for common in (old_common,new_common))
    value=previous[slot]
    if not isinstance(value,native.Atom) or value.quoted or native.val(value)!=native.ZERO or not empty:
        raise ValueError('Cannot preserve report layout with an unverified '+role+': '+oid)
    text=texts[1]
    end=target.end-1
    while text[end-1].isspace():
        end-=1
    start=target_marker.start
    after_marker=start+len(native.val(target_marker))
    restored=text[:start]+native.val(source_marker)+text[after_marker:end]+','+native.val(value)+text[end:]
    bom=b'\xef\xbb\xbf' if new_body.startswith(b'\xef\xbb\xbf') else b''
    return bom+restored.encode('utf-8')


def scalar_value(value, rule, field):
    if 'integer' in rule:
        if re.fullmatch(r'[0-9]+',value):
            number=int(value)
            if rule['integer']['min']<=number<=rule['integer']['max']:
                return str(number)
    elif value in rule['values']:
        return str(rule['values'][value])
    raise ValueError('Unsupported scalar extension property: '+field)


def verify(before_xml, after_xml, old_body, new_body, oid, name, kind, platform, *,
           collections=None, assignments=None, masked_fields=(), package_presence=None):
    layout=data_layout(kind,platform) if kind in DATA_OWNERS else (
        native_object_profiles.layout(kind,platform)
        if kind in {'CommonModule','Enum','DocumentNumerators','ChartOfAccounts'}|OWN_PROPERTY_PROFILES|METHOD_HANDLER_OWNERS|STRING_PROPERTY_OWNERS else {})
    scalars=layout.get('scalar_properties',{}) if kind not in DATA_OWNERS or kind in STRUCTURED_DATA_OWNERS-{'Enum'} else {}
    if kind=='ChartOfAccounts':
        scalars={'MaxExtDimensionCount':layout['scalar_properties']['MaxExtDimensionCount']}
    strings=layout.get('string_slots',{}) if kind in STRING_PROPERTY_OWNERS else {}
    assignments=assignments or {}
    localized=layout.get('localized_properties',{}) if kind in OWN_PROPERTY_PROFILES else {}
    fields=scalars.keys()|strings.keys()|assignments.keys()|localized.keys()
    if kind=='Configuration':
        fields.update(ROOT_SCALARS)
    if kind=='Language':
        fields.add('LanguageCode')
    if kind in ('CommonTemplate','Template'):
        fields.add('TemplateType')
    resource_state_edit=None
    if package_presence is not None:
        import extension_property_states

        resource_state_edit=extension_property_states.mask_xdto_schema_edit(
            (before_xml,after_xml),(old_body,new_body),oid,name,kind,package_presence)
        before_xml,after_xml,old_body,new_body=resource_state_edit
    elif kind=='Task' or b'PropertyState' in before_xml or b'PropertyState' in after_xml:
        import extension_property_states

        property_kind=metadata_structure.xml_name(kind)
        if property_kind in extension_property_states.OWNER_STATES:
            resource_state_edit=extension_property_states.mask_verified_edit(
                (before_xml,after_xml),(old_body,new_body),oid,name,property_kind)
            if resource_state_edit is not None:
                before_xml,after_xml,old_body,new_body=resource_state_edit
    member_type_edits={}
    if kind in extension_member_types.OWNERS:
        declarations=[declaration(raw,oid,kind,name) for raw in (before_xml,after_xml)]
        member_type_edits=extension_member_types.changes(*declarations)
        if member_type_edits:
            (before_xml,old_body),(after_xml,new_body)=extension_member_types.mask_verified_edit(
                (before_xml,after_xml),(old_body,new_body),kind,platform,declarations,member_type_edits)
    external_field_edits={}
    if kind=='Table':
        import extension_grouped_properties

        before_xml,after_xml,external_field_edits=extension_grouped_properties.field_edits(before_xml,after_xml)
    definition, edits, enum, data_groups, data_features, commands, retained = changes(before_xml,after_xml,oid,name,kind,fields,collections or (),
                                 masked_fields=masked_fields,assignments=assignments,
                                 verified_resource_states=resource_state_edit is not None or bool(member_type_edits or external_field_edits))
    if kind in OWN_PROPERTY_PROFILES and (scalars.keys()|localized.keys())&edits.keys() and definition.findtext(
            Q+'Properties/'+Q+'ObjectBelonging') not in (None,'Own'):
        raise ValueError(f'{kind} properties require an own declaration: {oid}')
    if kind=='Subsystem' and 'Content' in masked_fields and definition.findtext(
            Q+'Properties/'+Q+'ObjectBelonging')=='Adopted':
        import extension_property_states

        original,_,previous,_,expected=extension_property_states.subsystem_collection_state(old_body,new_body,oid)
        if previous!=expected:
            old_body=extension_property_states.write_states(*original[:2],{
                extension_property_states.SUBSYSTEM_COLLECTION_STATE: expected})
    common_id = oid
    if kind == 'Configuration':
        features = [node.findtext(XR+'ObjectId') for node in definition.iter(XR+'ContainedObject')
                    if node.findtext(XR+'ClassId') == configuration.ROOT_FEATURE_CLASS]
        if len(features)!=1:
            raise ValueError('Extension root requires one common feature')
        common_id = compiled_graph.identifier(features[0])

    before = native.Parser(old_body.decode('utf-8-sig')).documents()
    after = native.Parser(new_body.decode('utf-8-sig')).documents()
    old_common = compiled_graph.common_identity(before,common_id,name)
    new_common = compiled_graph.common_identity(after,common_id,name)
    if 'Comment' in edits and min(len(old_common),len(new_common))<=COMMON_PROPERTY_SLOTS['Comment']:
        raise ValueError('Unsupported extension comment layout: '+oid)
    for field,(old,new) in edits.items():
        if field=='TemplateType':
            if definition.findtext(Q+'Properties/'+Q+'ObjectBelonging') not in (None,'Own'):
                raise ValueError('TemplateType edit requires an own extension template: '+oid)
            previous,current=(native_streams.template_content_field(kind,documents) for documents in (before,after))
            if tuple(native_streams.TEMPLATE_TYPES.get(native.val(atom)) for atom in (previous,current))!=(old,new):
                raise ValueError('Compiled extension body differs from the declared TemplateType: '+oid)
            current.value=previous.value
            continue
        if field=='Synonym':
            verified_synonym(new_common,new,oid)
            new_common[COMMON_PROPERTY_SLOTS[field]]=verified_synonym(old_common,old,oid)
            continue
        if field in localized:
            *path,slot=localized[field]
            try:
                previous,current=(native_object_reader.at(documents[0],path) for documents in (before,after))
                if (presentations.pairs(previous[slot]),presentations.pairs(current[slot]))!=(old,new):
                    raise ValueError(f'Compiled extension body differs from the declared {field}: {oid}')
            except (TypeError,IndexError):
                raise ValueError(f'Unsupported extension {field} layout: {oid}') from None
            current[slot]=previous[slot]
            continue
        if kind=='Configuration' and field in ROOT_SCALARS:
            old_atoms=root_scalar_atoms(before,oid,platform,field,old)
            new_atoms=root_scalar_atoms(after,oid,platform,field,new)
            for old_atom,new_atom in zip(old_atoms,new_atoms):
                new_atom.value=old_atom.value
            continue
        quoted = field not in scalars and field not in assignments
        if field == 'Comment':
            slot=COMMON_PROPERTY_SLOTS[field]
            old_atom, new_atom = old_common[slot], new_common[slot]
        elif field == 'Version':
            old_atom = configuration_version_atom(before,oid,platform)
            new_atom = configuration_version_atom(after,oid,platform)
        elif kind=='Language' and field=='LanguageCode':
            old_atom=native_object_reader.language_code_field(before,old_common)
            new_atom=native_object_reader.language_code_field(after,new_common)
        elif kind=='Configuration' and field=='DefaultLanguage':
            old,new=assignments[field]
            old_atom,new_atom=(configuration.default_language_field(docs,oid,platform,include_extension=True)[1]
                              for docs in (before,after))
        elif kind=='StyleItem' and field=='Value':
            quoted=False
            old,new=(str(int.from_bytes(bytes.fromhex(value[1:]),'little')) for value in (old,new))
            try:
                old_atom,new_atom=(native_object_reader.at(document[0],(1,2,3,2,0)) for document in (before,after))
            except (TypeError,IndexError):
                raise ValueError('Unsupported extension style color layout: '+oid) from None
        elif kind=='CommonCommand' and field=='Group':
            old,new=assignments[field]
            old_atom,new_atom=(native_commands.common_group_atom(documents) for documents in (before,after))
        elif field in assignments and kind in native_object_reader.ASSIGNMENT_LAYOUTS:
            old,new=(value or native.ZERO for value in assignments[field])
            old_atom,new_atom=(native_object_reader.declaration_assignment_fields(documents,oid,kind)[field]
                               for documents in (before,after))
        else:
            if field in strings:
                path=strings[field]
            elif field in assignments:
                path=native_object_profiles.layout(kind,platform)['reference_values'][field]['path']
                old,new=(value or native.ZERO for value in assignments[field])
            else:
                rule = scalars[field]
                path=rule['path']
                quoted=rule.get('quoted',False)
                old,new=(scalar_value(value,rule,field) for value in (old,new))
            try:
                old_atom = native_object_reader.at(before[0],path)
                new_atom = native_object_reader.at(after[0],path)
            except (TypeError,IndexError):
                raise ValueError('Unsupported scalar extension property layout: '+field) from None
        if (not isinstance(old_atom,native.Atom) or not isinstance(new_atom,native.Atom)
                or old_atom.quoted!=quoted or new_atom.quoted!=quoted
                or configuration.normalize_text_property(old_atom.value)!=configuration.normalize_text_property(old)
                or configuration.normalize_text_property(new_atom.value)!=configuration.normalize_text_property(new)):
            raise ValueError('Compiled extension body differs from the declared '+field+': '+oid)
        new_atom.value = old_atom.value
    for cls in (collections or {}).values():
        mask_registration(before,cls)
        mask_registration(after,cls)
    if enum is not None:
        verify_enum_values(before,enum[0],layout,oid)
        verify_enum_values(after,enum[1],layout,oid)
    if commands is not None and any(list(native_commands.names(documents[0],layout).items())!=expected
                                   for documents,expected in zip((before,after),commands)):
        raise ValueError('Native extension inline command names, identities or order differ from XML: '+oid)
    if data_features is not None:
        for documents,expected in zip((before,after),data_features):
            mask_data_collections(documents,data_groups,expected,layout,oid,kind,retained)
    if masked_fields:
        xml_kind=metadata_structure.xml_name(kind)
        adopted=xml_kind in extension_adopted_type.TYPE_OWNERS and definition.findtext(
            Q+'Properties/'+Q+'ObjectBelonging')=='Adopted'
        if adopted and 'Type' in masked_fields:
            prior,target=(extension_adopted_type.registration(common) for common in (old_common,new_common))
            if prior.checked or target.checked:
                base=[extension_adopted_type.base_pattern(docs,oid,xml_kind,platform) for docs in (before,after)]
                if not target.checked and native.render(base[1]) not in (extension_adopted_type.UNCHECKED_PATTERN,'{"Pattern"}'):
                    raise ValueError('Inactive adopted Type has an unexpected native Pattern: '+oid)
                for pattern in base:
                    pattern[1:]=[]
        reference_fields=set(masked_fields)-{'Picture'}
        for documents in (before,after):
            if 'Picture' in masked_fields:
                native_picture.declaration_field(documents,kind).clear()
            if not reference_fields:
                continue
            if kind=='Subsystem':
                native_object_reader.subsystem_content_field(documents)[1:]=[native.atom(0)]
            elif kind=='PaletteColor':
                native_object_reader.palette_color_field(documents).clear()
            elif xml_kind in native_object_reader.DECLARATION_REFERENCE_SLOTS:
                fields=native_object_reader.declaration_reference_fields(documents,oid,xml_kind,platform)
                for field in masked_fields:
                    fields[field].clear()
            elif kind in native_object_reader.TYPE_PATTERN_LAYOUTS or xml_kind in extension_adopted_type.TYPE_OWNERS:
                if adopted:
                    common=compiled_graph.common_identity(documents,oid,name)
                    if 'Type' in masked_fields:
                        common[:]=extension_adopted_type.registration(common).header
                    if 'DataSeparation' in masked_fields:
                        common[:]=extension_adopted_type.without_separation_control(common)
                elif native_object_reader.declaration_type_property(kind) in masked_fields:
                    native_object_reader.declaration_type_pattern(documents,oid,kind)[1:]=[]
                if kind=='CommonAttribute' and not adopted:
                    body=common_attribute_references.descriptor(documents)
                    for field in masked_fields-{'Type'}:
                        slot=2 if field=='Content' else common_attribute_references.SEPARATION_SLOTS[field]
                        body[slot].clear()
            elif kind in METHOD_HANDLER_OWNERS:
                _,_,slot=native_object_reader.METHOD_HANDLER_LAYOUTS[kind]
                del documents[0][1][slot:slot+2]
            else:
                fields=native_object_reader.functional_option_fields(documents,oid,kind)
                for field in masked_fields:
                    fields[native_object_reader.FUNCTIONAL_OPTION_FIELDS[kind][field]]=native.atom(0)
    if kind=='Table' and definition.findtext(Q+'Properties/'+Q+'ObjectBelonging')=='Adopted':
        extension_grouped_properties.align_registration_order(before,after,oid,name,platform)
        if external_field_edits:
            extension_grouped_properties.verify_field_edits(before,after,external_field_edits,platform)
    if [native.render(row) for row in before] != [native.render(row) for row in after]:
        raise ValueError('Compiled extension body changed outside verified properties: '+oid)
    return data_features
