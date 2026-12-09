"""Temporary declarations that bind XML type names to the intended native UUIDs."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_OID, uuid5
from xml.etree import ElementTree as ET

import compiled_graph
import configuration_export
import export_snapshot
import metadata_type_references
import metadata_type_sets
import native_collections
import native_metadata as native
import native_object_profiles
import native_object_reader
from native_type_set_export import is_direct_reference
import platform_profiles
import xml_compare
import xml_namespaces
import xml_qnames
import xml_type_text


Q = configuration_export.Q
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
    root_id=str(uuid5(NAMESPACE_OID,compiled_graph.identifier(configuration.get('uuid',''))+'/'+purpose))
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
    metadata = ET.Element(Q+'MetaDataObject',version=configuration.get('version'))
    node = ET.SubElement(metadata,Q+CATALOG,uuid=oid)
    info = ET.SubElement(node,Q+'InternalInfo')
    for category in native_object_profiles.reference_types(CATALOG).values():
        generated = ET.SubElement(info,compiled_graph.XR+'GeneratedType',category=category,
                                  name=native_object_profiles.generated_name(CATALOG,category,name))
        for field in ('TypeId','ValueId'):
            value = str(uuid5(NAMESPACE_OID,name+'/'+category+'/'+field))
            if reference_type and (category,field)==('Ref','TypeId'):
                value = reference_type
            ET.SubElement(generated,compiled_graph.XR+field).text = value
    props = ET.SubElement(node,Q+'Properties')
    ET.SubElement(props,Q+'Name').text = name
    for prop,value in layout['defaults'].items():
        ET.SubElement(props,Q+prop).text = value
    return oid,metadata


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
    from ibcmd_backend import open_cf_records

    config=ET.fromstring(configuration_xml)
    children=config[0].find(Q+'ChildObjects')
    projection=TypeProjection(inventory,label=label)
    files,donors={},{}
    for key,(field,scopes) in declarations.items():
        name='CRSType'+key.replace('-','')
        projected=deepcopy(field)
        projection.bind(field,projected,scopes,local=True)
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
                compiled_graph.common_identity(documents,oid,name)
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
    from ibcmd_backend import open_cf_records, replace_records
    from native_export_recovery import output_bytes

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
                compiled_graph.common_identity(documents,oid,name)
                pattern=native_object_reader.declaration_type_pattern(documents,oid,'DefinedType')
                replacements[oid]=native_collections.splice(raw,text,[(pattern.start,pattern.end,patterns[key])])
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
