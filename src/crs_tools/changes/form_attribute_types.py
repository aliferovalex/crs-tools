"""Resolve form reference types through version-checked native metadata bodies."""
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits as limits
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.changes import metadata_type_references as references
from crs_tools.metadata import metadata_type_sets as type_sets
from crs_tools.changes import native_references
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames
from crs_tools.formats import xml_type_text

Q='{http://v8.1c.ru/8.3/xcf/logform}'
CORE='{http://v8.1c.ru/8.1/data/core}'
DCS_SETTINGS='http://v8.1c.ru/8.1/data-composition-system/settings'
SETTINGS_COMPOSER_UUID='cab0d12b-3c88-4993-8edc-8c3827cadc7d'


def renamed_type_aliases(source_record,target_record):
    """Match the old and new names of one retained generated type."""
    from crs_tools.formats.xml_qnames import XR
    from crs_tools.metadata.native_identity import identifier

    def bindings(record):
        result={}
        for row in record['node'].iter(XR+'GeneratedType'):
            name=row.get('name');type_id=row.findtext(XR+'TypeId');value_id=row.findtext(XR+'ValueId')
            if not name or not type_id:raise ValueError('Incomplete generated type declaration')
            type_id=identifier(type_id)
            if type_id in result:raise ValueError('Duplicate declared generated type identity')
            result[type_id]=(name,identifier(value_id) if value_id else None)
        return result

    old=bindings(source_record);new=bindings(target_record)
    return {old[key][0]:new[key][0] for key in old.keys()&new.keys()
            if old[key][1]==new[key][1] and old[key][0]!=new[key][0]}


def project_type_names(raw,renamed):
    """Mirror display-name changes in XML while the native type IDs stay fixed."""
    if not renamed:return raw
    text=raw.decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(text)
    changed=False
    for node in root.iter():
        if node.tag not in (CORE+'Type',CORE+'TypeSet') or not node.text:continue
        prefix,separator,name=node.text.rpartition(':')
        if name not in renamed or scopes[node].get(prefix)!=xml_type_text.CONFIG_NAMESPACE:continue
        node.text=prefix+separator+renamed[name]
        changed=True
    return xml_namespaces.render(root,text,scopes).encode('utf-8') if changed else raw


def required(xml,index=None):
    if xml is None:return set()
    if not isinstance(xml,str) or len(xml.encode('utf-8'))>limits.get('export_file_bytes') or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():raise ValueError('Invalid reference type XML')
    root,scopes=xml_namespaces.parse(xml)
    return references.required_nodes(root.iter(),index,scopes)


def single_reference_type(type_node, scopes):
    if type_node is None:return None
    declarations=[node for node in type_node if node.tag in (CORE+'Type',CORE+'TypeSet')]
    return references.declared_type(declarations[0],scopes) if len(declarations)==1 else None


def standalone_type(type_node, scopes):
    value=single_reference_type(type_node,scopes)
    return value if value in (type_sets.CONSTANTS_SET,type_sets.DYNAMIC_LIST,type_sets.REPORT_OBJECT) else None


def builtin_main_type(type_node, scopes):
    if type_node is None:
        return None
    declarations = [node for node in type_node if node.tag in (CORE+'Type',CORE+'TypeSet')]
    if len(declarations)!=1 or declarations[0].tag!=CORE+'Type':
        return None
    node = declarations[0]
    name = xml_qnames.qname(xml_type_text.text(node),xml_namespaces.context(scopes,node))
    if name==(xml_qnames.XSD,'string'):
        return 'S'
    if name==(DCS_SETTINGS,'SettingsComposer'):
        return SETTINGS_COMPOSER_UUID
    return None


def typed_attributes(root, scopes, type_name):
    return {attr.get('name'): '1' if attr.findtext(Q+'MainAttribute')=='true' else '0'
            for attr in root.findall(Q+'Attributes/'+Q+'Attribute')
            if single_reference_type(attr.find(Q+'Type'),scopes)==type_name}


def local_column_paths(attribute, owner_paths):
    """Read paths declared by this form attribute under its verified tables."""
    alias = attribute.get('name')
    columns = attribute.find(Q+'Columns')
    if columns is None or not alias:
        return set()
    paths = {alias+'.'+name for column in columns.findall(Q+'Column')
             if (name := column.get('name'))}
    for group in columns.findall(Q+'AdditionalColumns'):
        table = group.get('table')
        if table and table.startswith(alias+'.') and owner_paths.resolves('Object'+table[len(alias):],table=True):
            paths.update(table+'.'+name for column in group.findall(Q+'Column')
                         if (name := column.get('name')))
    return paths


def additional_column_bindings(attribute, owner_paths):
    """Return native column components for form columns under verified tables."""
    from crs_tools.metadata.forms import native_form_reader
    alias = attribute.get('name')
    if not alias:
        return {}
    result = {}
    for group in attribute.findall(Q+'Columns/'+Q+'AdditionalColumns'):
        table = group.get('table', '')
        if not table.startswith(alias+'.'):
            continue
        path = 'Object'+table[len(alias):]
        if path not in owner_paths.tables:
            continue
        prefix = native_form_reader.binding_components(owner_paths[path],2)
        for column in group.findall(Q+'Column'):
            name,identity = column.get('name'),column.get('id','')
            if not name or not identity.isascii() or not identity.isdecimal():
                continue
            key = path+'.'+name
            if key in result:
                raise ValueError('Ambiguous form column binding: '+table+'.'+name)
            result[key] = (*prefix,'{'+identity+',5bdad865-f2c5-434b-8041-ba4aad3b6687}')
    return result


def constant_fields(root, scopes):
    """Find declared constant names in data paths and UseAlways fields."""
    attributes=typed_attributes(root,scopes,type_sets.CONSTANTS_SET)
    if not attributes:return set()
    fields=[*root.iter(Q+'DataPath'),*root.findall('.//'+Q+'UseAlways/'+Q+'Field')]
    result=set()
    for field in fields:
        alias, _, remainder=(field.text or '').strip().partition('.')
        if remainder and alias in attributes:result.add(remainder.split('.',1)[0])
    return result


def constant_names(xml):
    if not xml or 'ConstantsSet' not in xml:return set()
    root,scopes=xml_namespaces.parse(xml)
    return constant_fields(root,scopes)


def constant_bindings(xml, form, constants):
    """Verify declared attributes and resolve their native constant UUIDs."""
    from crs_tools.metadata import native_identity
    root,scopes=xml_namespaces.parse(xml)
    verify_typed_attributes(root,scopes,form,type_sets.CONSTANTS_SET,'constants set')
    bound=native_identity.atoms(form) & constants.keys()
    for name in constant_fields(root,scopes):
        matches=[oid for oid,value in constants.items() if value==name]
        if len(matches)!=1 or matches[0] not in bound:
            raise ValueError('Compiled form is missing a declared constant binding: '+name)
    return bound


def verify_typed_attributes(root,scopes,form,type_name,label):
    from crs_tools.metadata.forms import native_form_reader

    pattern='{"Pattern",{"#",'+type_sets.profile()[type_name]+'}}'
    actual={(s.val(entry[3]),s.val(entry[10])) for entry in native_form_reader.attribute_entries(form)
            if s.render(entry[5])==pattern}
    if not typed_attributes(root,scopes,type_name).items()<=actual:
        raise ValueError('Compiled form is missing a declared '+label+' attribute')


def verify_report_attributes(xml,form):
    root,scopes=xml_namespaces.parse(xml)
    verify_typed_attributes(root,scopes,form,type_sets.REPORT_OBJECT,'ReportObject')


def dynamic_declarations(root, scopes):
    """Read MainTable only in attributes declared as a dynamic list."""
    result={}
    for attr in root.findall(Q+'Attributes/'+Q+'Attribute'):
        if single_reference_type(attr.find(Q+'Type'),scopes)!=type_sets.DYNAMIC_LIST:continue
        name=attr.get('name')
        if not name or name in result:raise ValueError('Invalid DynamicList declaration')
        settings=attr.find(Q+'Settings')
        if settings is not None and xml_qnames.XSI+'type' in settings.attrib:
            category=xml_qnames.qname(settings.get(xml_qnames.XSI+'type'),xml_namespaces.context(scopes,settings))
            if category!=(Q[1:-1],'DynamicList'):raise ValueError('Invalid DynamicList settings type')
        table=(attr.findtext(Q+'Settings/'+Q+'MainTable') or '').strip()
        result[name]=('1' if attr.findtext(Q+'MainAttribute')=='true' else '0',table)
    return result


def dynamic_table_paths(xml):
    if not xml or 'DynamicList' not in xml:return set()
    root,scopes=xml_namespaces.parse(xml)
    return {path for _,path in dynamic_declarations(root,scopes).values() if path}


def dynamic_table_context(xml):
    result=set()
    for path in dynamic_table_paths(xml):
        kind,_,remainder=path.partition('.')
        name=remainder.split('.',1)[0]
        if not kind or not name:raise ValueError('Invalid DynamicList main table path')
        result.add((kind,name))
    return result


def dynamic_table_bindings(xml, form, path_for):
    from crs_tools.metadata.forms import native_form_reader

    root,scopes=xml_namespaces.parse(xml)
    native=native_form_reader.dynamic_list_tables(form)
    result=set()
    for name,(main,path) in dynamic_declarations(root,scopes).items():
        if name not in native or native[name][0]!=main:
            raise ValueError('Compiled form is missing a declared dynamic list attribute: '+name)
        oid=native[name][1]
        if not path:
            if oid!=s.ZERO:raise ValueError('Compiled dynamic list retained an undeclared main table: '+name)
            continue
        declared=path_for(oid) if oid!=s.ZERO else ''
        if not declared or (path!=declared and not path.startswith(declared+'.')):
            raise ValueError('Compiled dynamic list main table differs from its declaration: '+path)
        result.add(oid)
    return result


def reference_name(value):
    return references.reference_name(value)


def objects_for_xml(xml,request):
    index=request.get('_compiled_types')
    refs=required(xml,index)
    if not refs:return refs,{}
    constants=constant_names(xml)
    tables=dynamic_table_context(xml)
    if index is not None:
        objects=metadata_context.context_objects(request['context'])
        wanted=index.object_ids_required(refs)
        wanted={index.feature_owners.get(oid,oid) for oid in wanted}
        if constants or tables:
            reader=native_references.catalog(request)
            wanted.update(reader.select(kind,name,label='Referenced form data').object_id
                          for kind,name in tables | {('Constant',name) for name in constants})
        if not wanted<=objects.keys():raise ValueError('Referenced type is missing from current context')
        return refs,{oid:(oid,objects[oid][0]) for oid in wanted}
    wanted={reference_name(ref) for ref in refs if ref not in type_sets.profile()};selected={}
    wanted.update(tables | {('Constant',name) for name in constants})
    objects=metadata_context.context_objects(request['context'])
    if any(type_sets.groups().get(ref) is not None for ref in refs):
        roots=[docs[0] for docs in objects.values() if s.val(docs[0][2])==ids.class_id('Configuration') and s.val(docs[0][3])==s.ZERO]
        if len(roots)!=1:raise ValueError('Form type sets require one Configuration root')
        wanted.add(('Configuration',s.val(roots[0][9])))
    reader=native_references.Catalog(request,source_objects=objects)
    for key in wanted:
        target=reader.select(*key,label='Referenced form type')
        oid=target.object_id
        selected[key]=(oid,objects[oid][0])
    return refs,selected


def resolve(xml,request,storage=None,*,verified_types=None):
    declared=required(xml,request.get('_compiled_types'))
    verified={key:value for key,value in (verified_types or {}).items() if key in declared}
    return verified | references.resolve_required(declared-verified.keys(),request,storage)


def dependencies(xml,reader,storage=None):
    return references.required_object_ids(required(xml,reader.request.get('_compiled_types')),reader,storage)
