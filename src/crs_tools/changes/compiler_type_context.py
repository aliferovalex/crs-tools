"""Temporary declarations that bind XML type names to the intended native UUIDs."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_OID, uuid5
from xml.etree import ElementTree as ET

from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_snapshot
from crs_tools.changes import metadata_type_references
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import metadata_type_sets
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_object_reader
from crs_tools.changes.native_type_set_export import is_direct_reference
from crs_tools.runtime import platform_profiles
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames
from crs_tools.formats import xml_type_text


CATALOG = 'Catalog'


def extension_context(configuration_xml, platform, purpose):
    """Use the CFE's contained objects in a disposable regular configuration."""
    raw=configuration_xml.decode('utf-8-sig')
    xml_compare.document(raw)
    source,scopes=xml_namespaces.parse(raw)
    configuration=source.find(Q+'Configuration')
    ids=configuration.findall(Q+'InternalInfo/'+compiled_graph.XR+'ContainedObject')
    if not ids:
        raise ValueError('CFE compilation requires root contained objects')
    context=ET.Element(Q+'MetaDataObject',version=source.get('version'))
    root_id=str(uuid5(NAMESPACE_OID,native_identity.identifier(configuration.get('uuid',''))+'/'+purpose))
    root=ET.SubElement(context,Q+'Configuration',uuid=root_id)
    ET.SubElement(root,Q+'InternalInfo').extend(ids)
    props=ET.SubElement(root,Q+'Properties')
    ET.SubElement(props,Q+'Name').text='CRSResourceContext'
    old=platform_profiles.version_parts(platform)[:2]<=(8,3)
    ET.SubElement(props,Q+'CompatibilityMode').text='Version8_3_27' if old else 'Version8_5_1'
    ET.SubElement(root,Q+'ChildObjects')
    return xml_namespaces.render(context,raw,scopes).encode('utf-8')


def catalog(configuration, name, layout, *, reference_type=None):
    oid = str(uuid5(NAMESPACE_OID,name))
    pairs={}
    for category in native_object_profiles.reference_types(CATALOG).values():
        type_id=str(uuid5(NAMESPACE_OID,name+'/'+category+'/TypeId'))
        if reference_type and category=='Ref':type_id=reference_type
        pairs[category]=(type_id,str(uuid5(NAMESPACE_OID,name+'/'+category+'/ValueId')))
    return oid,owner_declaration(configuration,CATALOG,oid,name,layout,pairs)


def owner_declaration(configuration,kind,oid,name,layout,pairs):
    """Build a disposable compiler declaration. Never a source or target record."""
    metadata = ET.Element(Q+'MetaDataObject',version=configuration.get('version'))
    node = ET.SubElement(metadata,Q+native_object_profiles.xml_kind(kind),uuid=oid)
    _generated_types(node,kind,name,pairs)
    props = ET.SubElement(node,Q+'Properties')
    ET.SubElement(props,Q+'Name').text = name
    for prop,value in layout['defaults'].items():
        ET.SubElement(props,Q+prop).text = value
    return metadata


def _generated_types(node,kind,name,pairs):
    info = ET.SubElement(node,Q+'InternalInfo')
    for category,(type_id,value_id) in pairs.items():
        generated = ET.SubElement(info,compiled_graph.XR+'GeneratedType',category=category,
                                  name=native_object_profiles.generated_name(kind,category,name))
        ET.SubElement(generated,compiled_graph.XR+'TypeId').text=type_id
        ET.SubElement(generated,compiled_graph.XR+'ValueId').text=value_id


def _attribute_defaults(props, *, catalog_item):
    defaults={'Indexing':'DontIndex','FillChecking':'DontCheck','FullTextSearch':'Use','DataHistory':'Use'}
    if catalog_item:defaults['Use']='ForItem'
    defaults['ChoiceFoldersAndItems']='Items'
    for field,value in defaults.items():
        ET.SubElement(props,Q+field).text=value


def _field_members(owner,proof,members):
    """Keep attributes scoped to the owner or their proven section."""
    groups={'':ET.SubElement(owner,Q+'ChildObjects')}
    for name,oid,pairs in sorted(members.values()):
        if not pairs:continue
        section=ET.SubElement(groups[''],Q+'TabularSection',uuid=oid)
        _generated_types(section,proof.kind,proof.name+'.'+name,
                         {'TabularSection':pairs[:2],'TabularSectionRow':pairs[2:]})
        props=ET.SubElement(section,Q+'Properties')
        ET.SubElement(props,Q+'Name').text=name
        ET.SubElement(props,Q+'FillChecking').text='DontCheck'
        if proof.kind==CATALOG:ET.SubElement(props,Q+'Use').text='ForItem'
        ET.SubElement(props,Q+'LineNumberLength').text='9'
        groups[name]=ET.SubElement(section,Q+'ChildObjects')
    for path,oid,pairs in sorted(members.values()):
        if pairs:continue
        scope,_,name=path.rpartition('.')
        if scope not in groups:raise ValueError('Missing field scope: '+path)
        props=ET.SubElement(ET.SubElement(groups[scope],Q+'Attribute',uuid=oid),Q+'Properties')
        ET.SubElement(props,Q+'Name').text=name
        _attribute_defaults(props,catalog_item=proof.kind==CATALOG and not scope)


def add_field_owners(files,bindings,platform,*,root_selected):
    """Supply registered identities only in the isolated compiler workspace."""
    if not bindings:return
    raw=files['Configuration.xml'].decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(raw)
    children=root[0].find(Q+'ChildObjects')
    if children is None:raise ValueError('Missing compiler context registration list')
    staged={}
    identities={}
    for proof in bindings.values():
        kind=native_object_profiles.xml_kind(proof.kind)
        path=metadata_structure.folder(kind)+'/'+proof.name+'.xml'
        if path in files:raise ValueError('Field context would replace a real declaration: '+path)
        previous,members=staged.setdefault(path,(proof,{}))
        if (previous.owner,previous.identities)!=(proof.owner,proof.identities):
            raise ValueError('Conflicting field owner: '+path)
        for member in proof.members():
            name,oid,pairs=member
            if (members.setdefault(name.casefold(),member)!=member
                    or any(identities.setdefault(key,(path,name,i))!=(path,name,i)
                           for i,key in enumerate((oid,*pairs)))):
                raise ValueError('Conflicting field identity: '+path+'.'+name)
    for path,(proof,members) in staged.items():
        kind=native_object_profiles.xml_kind(proof.kind)
        layout=native_object_profiles.layout(proof.kind,platform)
        categories=layout.get('generated_categories',('Object','Ref','Selection','List','Manager'))
        if len(proof.identities)!=2*len(categories):raise ValueError('Incomplete compiler context identities: '+path)
        pairs={key:proof.identities[2*i:2*i+2] for i,key in enumerate(categories)}
        declaration=owner_declaration(root,proof.kind,proof.owner,proof.name,layout,pairs)
        if members:_field_members(declaration[0],proof,members)
        if proof.name not in (node.text for node in children.findall(Q+kind)):
            if root_selected:raise ValueError('Field context would change the selected configuration root')
            ET.SubElement(children,Q+kind).text=proof.name
        files[path]=ET.tostring(declaration,encoding='utf-8')
    if not root_selected:files['Configuration.xml']=xml_namespaces.render(root,raw,scopes).encode('utf-8')


def compile_attribute_presentations(compiler,configuration_xml,fields,platform):
    """Compile localized property values with a disposable standard attribute owner."""
    from crs_tools.formats import cf_records
    from crs_tools.exports import owner_declaration_export as presentations

    config=ET.fromstring(extension_context(configuration_xml,platform,'field-presentations'))
    name='CRSFieldPresentations'
    oid,owner=catalog(config,name,native_object_profiles.layout(CATALOG,platform))
    ET.SubElement(config[0].find(Q+'ChildObjects'),Q+CATALOG).text=name
    children=ET.SubElement(owner[0],Q+'ChildObjects')
    for key,properties in fields.items():
        attribute=ET.SubElement(children,Q+'Attribute',uuid=key)
        props=ET.SubElement(attribute,Q+'Properties')
        ET.SubElement(props,Q+'Name').text='CRSField'+key.replace('-','')
        primitive=ET.SubElement(props,Q+'Type')
        ET.SubElement(primitive,xml_type_text.Q+'Type',{'xmlns:xs':xml_qnames.XSD}).text='xs:boolean'
        props.extend(deepcopy(node) for node in properties.values())
        _attribute_defaults(props,catalog_item=True)
    files={'Configuration.xml':ET.tostring(config,encoding='utf-8'),
           'Catalogs/'+name+'.xml':ET.tostring(owner,encoding='utf-8')}
    with TemporaryDirectory(prefix='compiled-field-presentations-',dir=compiler.work) as temporary:
        work=Path(temporary)
        source,output=work/'xml',work/'presentations.cf'
        export_snapshot.write_files(source,files,exclusive=True)
        compiler.execute('cf','bootstrap',source,output,'--platform',platform,'--base-free')
        with cf_records.open_cf_records(output,file_backed=True) as read:
            raw=read(oid)[1].decode('utf-8-sig')
    parts=presentations.owner_parts(raw,oid,CATALOG)
    if parts is None:
        raise ValueError('Compiler did not return the presentation attribute owner')
    result={}
    for location,values in presentations.native_fields(parts,oid,CATALOG):
        if len(location)!=2:
            continue
        _,key,field_name=location[1]
        if key not in fields or key in result or field_name!='CRSField'+key.replace('-',''):
            raise ValueError('Unexpected compiler field presentation identity: '+key)
        common=native_identity.common_identity(parts[0],key,field_name)
        values['Comment']=common[4]
        result[key]={field:values[field] for field in fields[key]}
    if result.keys()!=fields.keys():
        raise ValueError('Compiler field presentation identities differ from the selected fields')
    return result


def defined_type(configuration, name, field, *, type_id=None):
    oid=str(uuid5(NAMESPACE_OID,'DefinedType/'+name))
    tree=ET.Element(Q+'MetaDataObject',version=configuration.get('version'))
    node=ET.SubElement(tree,Q+'DefinedType',uuid=oid)
    info=ET.SubElement(node,Q+'InternalInfo')
    generated=ET.SubElement(info,compiled_graph.XR+'GeneratedType',name='DefinedType.'+name,category='DefinedType')
    ET.SubElement(generated,compiled_graph.XR+'TypeId').text=type_id or str(uuid5(NAMESPACE_OID,name+'/TypeId'))
    ET.SubElement(generated,compiled_graph.XR+'ValueId').text=str(uuid5(NAMESPACE_OID,name+'/ValueId'))
    properties=ET.SubElement(node,Q+'Properties')
    ET.SubElement(properties,Q+'Name').text=name
    properties.append(field)
    ET.SubElement(configuration[0].find(Q+'ChildObjects'),Q+'DefinedType').text=name
    return oid,ET.tostring(tree,encoding='utf-8')


def compiler_reference_name(identity):
    return 'CRSCompilerType'+identity.replace('-','')


class TypeProjection:
    def __init__(self, inventory, *, label):
        self.inventory = inventory
        self.label = label
        self.references = {}
        self.aliases = None
        self.prefixes = {xml_qnames.XSD:'xs',xml_type_text.CONFIG_NAMESPACE:'cfg',xml_namespaces.CORE:'v8'}

    def reference(self, name):
        if self.aliases is None:
            self.aliases = {}
            for record in self.inventory().values():
                for alias,identity in compiled_graph.generated_type_aliases(record).items():
                    if alias in self.aliases:
                        raise ValueError('Ambiguous '+self.label.lower()+': '+alias)
                    self.aliases[alias] = identity
        if name not in self.aliases:
            raise ValueError(self.label+' is absent from the target declarations: '+name)
        identity = self.aliases[name]
        return self.references.setdefault(identity,compiler_reference_name(identity))

    def bind(self, source, target, scopes, *, aliases=None, local=False):
        for before,after in zip(source.iter(),target.iter()):
            if before.tag not in (xml_type_text.Q+'Type',xml_type_text.Q+'TypeSet'):
                continue
            uri,name = xml_type_text.canonical(xml_qnames.qname(
                xml_type_text.text(before),xml_namespaces.context(scopes,before)))
            if uri == xml_type_text.CONFIG_NAMESPACE and 'cfg:'+name not in metadata_type_sets.profile():
                after.tag = xml_type_text.Q+'Type'
                direct = (aliases or {}).get(name)
                name = direct or 'CatalogRef.'+self.reference('cfg:'+name)
            prefix = self.prefixes.setdefault(uri,'type'+str(len(self.prefixes)))
            after.text = prefix+':'+name
            if local:
                after.set('xmlns:'+prefix,uri)

    def project(self, node, scopes):
        typed = deepcopy(node)
        self.bind(node,typed,scopes)
        return typed


def compile_patterns(compiler, configuration_xml, inventory, declarations, platform, *, label='Composite constant type'):
    """Compile complete Type fields with the stock DefinedType encoder."""
    from crs_tools.formats.cf_records import open_cf_records

    config=ET.fromstring(configuration_xml)
    children=config[0].find(Q+'ChildObjects')
    projection=TypeProjection(inventory,label=label)
    files,donors={},{}
    for key,(field,scopes) in declarations.items():
        name='CRSType'+key.replace('-','')
        projected=deepcopy(field)
        projection.bind(field,projected,scopes,local=True)
        projected.tag=Q+'Type'
        oid,files['DefinedTypes/'+name+'.xml']=defined_type(config,name,projected)
        donors[key]=oid,name
    for identity,name in projection.references.items():
        _,tree=catalog(config,name,native_object_profiles.layout(CATALOG,platform),reference_type=identity)
        ET.SubElement(children,Q+CATALOG).text=name
        files['Catalogs/'+name+'.xml']=ET.tostring(tree,encoding='utf-8')
    files['Configuration.xml']=ET.tostring(config,encoding='utf-8')
    with TemporaryDirectory(prefix='compiled-type-patterns-',dir=compiler.work) as temporary:
        work=Path(temporary)
        source,output=work/'xml',work/'types.cf'
        export_snapshot.write_files(source,files,exclusive=True)
        compiler.execute('cf','bootstrap',source,output,'--platform',platform,'--base-free')
        with open_cf_records(output,file_backed=True) as read:
            patterns={}
            for key,(oid,name) in donors.items():
                documents=native.Parser(read(oid)[1].decode('utf-8-sig')).documents()
                native_identity.common_identity(documents,oid,name)
                patterns[key]=native_object_reader.declaration_type_pattern(documents,oid,'DefinedType')
    return patterns


def restore_direct_reference_names(raw, names):
    root,scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    type_field = root[0].find(Q+'Properties/'+Q+'Type')
    if type_field is None:
        raise ValueError('Missing type in the compiler export')
    remaining = dict(names)
    replacements = {}
    for node in type_field.findall(xml_type_text.Q+'Type'):
        qualified = metadata_type_references.declared_type(node,scopes)
        if qualified is None:
            continue
        if qualified not in remaining:
            raise ValueError('Unexpected direct type in the compiler export: '+qualified)
        prefix,separator,_ = node.text.rpartition(':')
        replacements[node] = (prefix+separator+remaining.pop(qualified).removeprefix('cfg:')).encode()
    if remaining:
        raise ValueError('The compiler export omitted verified direct types')
    spans = xml_compare.element_spans(raw,root,replacements)
    for node,(start,end) in sorted(spans.items(),key=lambda item:item[1],reverse=True):
        start = xml_compare.XML_START_TAG.match(raw,start).end()
        closing = raw.rindex(b'</',start,end)
        raw = raw[:start]+replacements[node]+raw[closing:]
    return raw


def export_patterns(compiler, configuration_xml, patterns, references, platform):
    """Export whole native type patterns with the verified names of their owners."""
    from crs_tools.formats.cf_records import open_cf_records, replace_records
    from crs_tools.exports.export_files import output_bytes

    config=ET.fromstring(configuration_xml)
    files,donors={},{}
    primitive=ET.Element(Q+'Type')
    ET.SubElement(primitive,xml_type_text.Q+'Type',{'xmlns:xs':xml_qnames.XSD}).text='xs:boolean'
    occupied=set()
    direct={}
    for type_id,alias in references.items():
        if is_direct_reference(alias):
            name=compiler_reference_name(type_id)
            direct[type_id]='cfg:CatalogRef.'+name,alias
            _,tree=catalog(config,name,native_object_profiles.layout(CATALOG,platform),reference_type=type_id)
            ET.SubElement(config[0].find(Q+'ChildObjects'),Q+CATALOG).text=name
            files['Catalogs/'+name+'.xml']=ET.tostring(tree,encoding='utf-8')
            continue
        name=alias.removeprefix('cfg:DefinedType.')
        if name==alias or not name.isidentifier() or name.casefold() in occupied:
            raise ValueError('Ambiguous type declaration for native export: '+alias)
        occupied.add(name.casefold())
        _,files['DefinedTypes/'+name+'.xml']=defined_type(config,name,primitive,type_id=type_id)
    for key in patterns:
        name='CRSNativeType'+key.replace('-','')
        while name.casefold() in occupied:
            name+='X'
        occupied.add(name.casefold())
        path='DefinedTypes/'+name+'.xml'
        oid,files[path]=defined_type(config,name,primitive)
        donors[key]=oid,name,path
    files['Configuration.xml']=ET.tostring(config,encoding='utf-8')
    with TemporaryDirectory(prefix='native-type-export-',dir=compiler.work) as temporary:
        work=Path(temporary)
        source,base,projected,exported=(work/name for name in ('xml','base.cf','patterns.cf','export'))
        export_snapshot.write_files(source,files,exclusive=True)
        compiler.execute('cf','bootstrap',source,base,'--platform',platform,'--base-free')
        replacements={}
        with open_cf_records(base,file_backed=True) as read:
            for key,(oid,name,_) in donors.items():
                raw=read(oid)[1]
                text=raw.decode('utf-8-sig')
                documents=native.Parser(text).documents()
                native_identity.common_identity(documents,oid,name)
                pattern=native_object_reader.declaration_type_pattern(documents,oid,'DefinedType')
                replacements[oid]=splice(raw,text,[(pattern.start,pattern.end,patterns[key])])
        replace_records(base,projected,replacements,file_backed=True)
        report=compiler._stock_export(projected,exported,platform,allow_partial=False,indexed=False)
        rows={row['logical_key']:row for row in report['export']['storage']['entries']}
        result={}
        for key,(oid,_,path) in donors.items():
            row=rows.get(oid,{})
            if row.get('disposition')!='supported' or row.get('outputs')!=[path]:
                raise ValueError('Missing verified output for native type pattern: '+key)
            raw=output_bytes(exported,path)
            identities=(metadata_type_references.type_ids(native.Parser(patterns[key]).documents()) if direct else set())
            names=dict(direct[type_id] for type_id in identities & direct.keys())
            result[key]=restore_direct_reference_names(raw,names) if names else raw
    return result
