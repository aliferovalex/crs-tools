"""Compile the typed part of an external source function through ibcmd-rs."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.changes.bootstrap_ancestors import root_context_inputs

from crs_tools.changes.external_function_types import external_function_declarations, without_external_functions
from crs_tools.metadata import native_identity
from crs_tools.changes.compiler_type_context import TypeProjection, catalog
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.formats import cf_records
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_inline
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import role_rights_members
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


KIND = 'ExternalDataSource'
CATALOG = 'Catalog'
TYPED_PROPERTIES = ('Synonym','Comment','Type')
FUNCTION_PROPERTIES = frozenset(TYPED_PROPERTIES + ('Name','ReturnValue','ExpressionInDataSource'))


def declarations(data, owners, files):
    """Select complete function declarations in the current compiler context."""
    result = {}
    for oid in owners:
        definition = data['objects'][oid]['definition']
        if definition is None or definition['kind']!=KIND or definition['path'] not in files:
            continue
        path = definition['path']
        raw = files[path]
        members,_ = external_function_declarations(raw,oid)
        if members:
            result[oid] = dict(path=path,raw=raw,members=members)
    return result


def prune(files, functions):
    return {**files,**{row['path']:without_external_functions(row['raw'])
                      for row in functions.values()}}


def project_functions(raw, owner, metadata, layout, name, types):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes = xml_namespaces.parse(text)
    members,_ = external_function_declarations(raw,owner)
    functions = root[0].findall(Q+'ChildObjects/'+Q+'Function')
    if not functions or len(set(oid for oid,_ in members))!=len(functions):
        raise ValueError('Invalid external source function collection: '+owner)
    chains = [[dict(kind='Attribute',id=oid,name=member_name)] for oid,member_name in members]
    role_rights_members.write_members(metadata[0],CATALOG,name,chains,layout)
    values = []
    for function,attribute in zip(functions,metadata[0].find(Q+'ChildObjects')):
        props = function.find(Q+'Properties')
        names = {node.tag.removeprefix(Q) for node in props}
        if (len(function)!=1 or set(function.attrib)!={'uuid'} or len(names)!=len(props)
                or names!=FUNCTION_PROPERTIES or any(not node.tag.startswith(Q) for node in props)):
            raise ValueError('Unsupported external source function declaration: '+function.get('uuid',''))
        fields = attribute.find(Q+'Properties')
        for prop in TYPED_PROPERTIES:
            value = props.find(Q+prop)
            old = fields.find(Q+prop)
            index = list(fields).index(old)
            fields.remove(old)
            fields.insert(index,types.project(value,scopes) if prop=='Type' else deepcopy(value))
        returning = props.find(Q+'ReturnValue')
        expression = props.find(Q+'ExpressionInDataSource')
        if returning.attrib or len(returning) or expression.attrib or len(expression) or returning.text not in ('true','false'):
            raise ValueError('Invalid scalar external source function property: '+function.get('uuid',''))
        values.append((returning.text=='true',expression.text or ''))
    return members,values


def function_block(raw, oid, values, members):
    document = native.Parser(raw.decode('utf-8-sig')).documents()
    native_identity.common_identity(document,oid)
    profile = next(row['native'] for row in metadata_structure.profile(CATALOG)['collections'] if row['xml_name']=='Attribute')
    rows = native_inline.entries(document[0],profile)
    if len(rows)!=len(members):
        raise ValueError('Compiler changed the external function member count')
    collection = next(row['native']['collection_id'] for row in metadata_structure.profile(KIND)['collections']
                      if row['xml_name']=='Function')
    atom = native.atom
    result = [atom(collection),atom(len(rows))]
    for row,(identity,name),(returns,expression) in zip(rows,members,values):
        field = role_rights_members.field_identity(row,'Attribute',('6','8'))
        if (field['id'],field['name'])!=(identity,name):
            raise ValueError('Compiler changed an external function identity: '+identity)
        expression = atom(expression,True)
        result.append([[atom(0),row[0][1],atom(int(returns)),[atom(0),expression,expression,[atom(0)]*3]],atom(0)])
    return native.render_native_text(result)


def compile_blocks(compiler, platform, root, root_body, declarations, inventory, *, include_extension=False):
    """Return one verified typed function block per selected source UUID."""
    _, files = root_context_inputs(
        dict(root_id=root,objects={root:{}}),root_body,platform,{},with_dependencies=False,
        include_extension=include_extension)
    configuration = ET.fromstring(files['Configuration.xml'])
    children = configuration[0].find(Q+'ChildObjects')
    layout = native_object_profiles.layout(CATALOG,platform)
    types = TypeProjection(inventory,label='External function return type')
    projected = {}
    for oid,raw in sorted(declarations.items()):
        name = 'CRSFunctions'+oid.replace('-','')
        key,metadata = catalog(configuration,name,layout)
        members,values = project_functions(raw,oid,metadata,layout,name,types)
        projected[oid] = (name,key,metadata,members,values)
    for identity,name in sorted(types.references.items()):
        _,metadata = catalog(configuration,name,layout,reference_type=identity)
        files['Catalogs/'+name+'.xml'] = ET.tostring(metadata,encoding='utf-8')
        ET.SubElement(children,Q+CATALOG).text = name
    for name,_,metadata,_,_ in projected.values():
        for uri,prefix in types.prefixes.items():
            metadata.set('xmlns:'+prefix,uri)
        files['Catalogs/'+name+'.xml'] = ET.tostring(metadata,encoding='utf-8')
        ET.SubElement(children,Q+CATALOG).text = name
    files['Configuration.xml'] = ET.tostring(configuration,encoding='utf-8')
    with TemporaryDirectory(prefix='external-functions-',dir=compiler.work) as temporary:
        source = Path(temporary)/'source'
        output = Path(temporary)/'functions.cf'
        write_bootstrap_source(source,files)
        compiler.execute('cf','bootstrap',source,output,'--platform',platform,'--base-free')
        compiled = cf_records.read_records(output,{row[1] for row in projected.values()})
    return {oid:function_block(compiled[key],key,values,members)
            for oid,(_,key,_,members,values) in projected.items()}


def compile_declarations(compiler, platform, root, read_root, functions, inventory, *, include_extension=False):
    if not functions:
        return {}
    return compile_blocks(compiler,platform,root,read_root(root),
                          {oid:row['raw'] for oid,row in functions.items()},inventory,
                          include_extension=include_extension)
