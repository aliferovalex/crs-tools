"""Verify extension declarations and inline collections against native identities."""
from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.metadata import native_identity, metadata_structure, native_commands, native_features, native_inline
from crs_tools.metadata import native_object_profiles, native_object_reader, native_streams, native_tabular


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


def adoption_bindings(record):
    """Read declared base UUIDs for a root object and its embedded adoptions."""
    q=export_coverage.Q
    bindings={}
    for node in record['node'].iter():
        if 'uuid' not in node.attrib:
            continue
        props=node.find(q+'Properties')
        if props is None or props.findtext(q+'ObjectBelonging')!='Adopted':
            continue
        declared=props.findall(q+'ExtendedConfigurationObject')
        identity=native_identity.identifier(node.get('uuid'))
        if len(declared)!=1 or len(declared[0]) or declared[0].attrib or not declared[0].text:
            raise ValueError('New extension object requires an own declaration or a verified adoption: '+identity)
        bindings[identity]=native_identity.identifier(declared[0].text)
    if record['id'] not in bindings:
        raise ValueError('New extension object requires an own declaration or a verified adoption: '+record['id'])
    return bindings
