"""Bind qualified external source types in managed form XML to native UUIDs."""

from pathlib import Path
from types import SimpleNamespace

from crs_tools.changes.external_owner_headers import BODY_KINDS as KINDS
from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_type_references as references
from crs_tools.exports import export_files
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_references
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_type_text


Q = native_form_reader.Q
CORE = xml_type_text.Q
TYPE_ID = CORE+'TypeId'

CHILDREN = {'ExternalDataSource':('Table','Cube'), 'Cube':('DimensionTable',)}


def external(value):
    return value is not None and value.startswith('cfg:ExternalDataSource') and references.reference_definition(value)[0] in KINDS


def project(text, resolve, *, accepts=external):
    """Keep the original XML for verification, stage only known type names."""
    if accepts is external and 'ExternalDataSource' not in text:
        return text
    root,scopes = xml_namespaces.parse(text)
    if root.tag != Q+'Form' and (accepts is external or root.tag!='{'+xml_namespaces.MD+'}MetaDataObject'):
        return text
    changed = False
    for node in root.iter():
        if node.tag not in (CORE+'Type',CORE+'TypeSet'):
            continue
        value = references.declared_type(node,scopes)
        if accepts(value):
            node.tag = TYPE_ID
            node.text = resolve(value)
            changed = True
    return xml_namespaces.render(root,text,scopes) if changed else text


def generated(raw, oid, name, kind, platform):
    layout = native_object_profiles.layout(kind,platform)
    identity = SimpleNamespace(object_id=oid,name=name)
    values = native_references.generated_ids(raw,identity,layout)
    return dict(zip(layout['generated_categories'],values[::2]))


def registered_names(read, root, platform, available, wanted):
    """Read only the native external branch and validate qualified owner names."""
    names = {}
    seen = set()

    def visit(oid, kind, ancestors):
        if oid in seen:
            raise ValueError('Ambiguous native external source type owner')
        seen.add(oid)
        if oid not in available:
            return
        raw = read(oid)[1]
        documents = native.Parser(raw.decode('utf-8-sig')).documents()
        name = native.val(native_identity.common_identity(documents,oid)[2])
        path = (*ancestors,name)
        if wanted & native_identity.atoms(documents):
            for category,identity in generated(raw,oid,name,kind,platform).items():
                if identity not in wanted:
                    continue
                alias = native_object_profiles.generated_name(kind,category,'.'.join(path))
                if identity in names:
                    raise ValueError('Multiple external types claim native identity: '+identity)
                names[identity] = alias
        children = CHILDREN.get(kind,())
        if children:
            collections = native_object_reader.stored_collections(documents[0],kind)
            for child_kind in children:
                for child in collections.get(metadata_identifiers.class_id(child_kind),()):
                    visit(child,child_kind,path)

    root_docs = native.Parser(read(root)[1].decode('utf-8-sig')).documents()
    collections = native_configuration_reader.stored_collections(root_docs,root,platform)
    for source in collections.get(metadata_identifiers.class_id('ExternalDataSource'),()):
        visit(source,'ExternalDataSource',())
    return names


def recover(root, text, scopes, stream, names):
    """Use only IDs present as actual native type patterns in this managed form."""
    native_ids = references.type_ids(native_form_reader.interface(stream))
    for node in root.iter(TYPE_ID):
        identity = native_identity.identifier(node.text)
        if identity not in names:
            continue
        if identity not in native_ids or node.attrib or len(node):
            raise ValueError('External type in exported XML differs from the native form')
        node.tag = CORE+'Type'
        node.text = 'cfg:'+names[identity]
        node.set('xmlns:cfg',xml_type_text.CONFIG_NAMESPACE)
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def form_type_ids(raw):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    tree,scopes = xml_namespaces.parse(text)
    wanted = {native_identity.identifier(node.text) for node in tree.iter(TYPE_ID)} if tree.tag==Q+'Form' else set()
    return text,tree,scopes,wanted


def recover_addressed(raw, stream, image, root, platform):
    if b'TypeId' not in raw:
        return raw
    text,tree,scopes,wanted = form_type_ids(raw)
    if not wanted:
        return raw
    names = registered_names(lambda key:(None,image[key]),root,platform,image.keys(),wanted)
    return recover(tree,text,scopes,stream,names) if names else raw


def supplement(source, directory, platform, report, *, indexed):
    from crs_tools.exports.calculation_form_export import replace_index
    from crs_tools.formats.cf_records import open_cf_records, root_identity

    entries = report.get('export',{}).get('storage',{}).get('entries',())
    if not any(path.startswith('ExternalDataSources/') for row in entries for path in row.get('outputs',())):
        return
    directory = Path(directory).resolve()
    candidates = {}
    wanted = set()
    for row in entries:
        key = row['logical_key']
        if row.get('disposition')!='supported' or row.get('part_count')!=1 or not key.endswith('.0'):
            continue
        for path in row.get('outputs',()):
            if not path.endswith('/Ext/Form.xml'):
                continue
            file = export_files.export_path(directory,path)
            if file.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Oversized managed form XML in external type export')
            raw = file.read_bytes()
            if b'TypeId' not in raw:
                continue
            _,_,_,ids = form_type_ids(raw)
            if ids:
                if path in candidates:
                    raise ValueError('Multiple native records claim one managed form')
                candidates[path] = key,file,ids
                wanted.update(ids)
    if not wanted:
        return
    if (report.get('command')!='export' or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=directory):
        raise ValueError('External form types were exported from another CF or directory')
    edits = {}
    with open_cf_records(source,file_backed=True) as read:
        root = str(root_identity(read('root')[1]))
        available = {row['logical_key'] for row in entries if row.get('disposition')=='supported'}
        names = registered_names(read,root,platform,available,wanted)
        for path,(key,file,ids) in candidates.items():
            if ids & names.keys():
                before = file.read_bytes()
                text,tree,scopes,current = form_type_ids(before)
                if current != ids:
                    raise ValueError('Exported form changed while resolving external types: '+path)
                edits[path] = key,before,recover(tree,text,scopes,read(key)[1],names)
    index = None
    if edits and indexed:
        aliases = {canonical.removesuffix('.xml')+'/Ext/Form.xml':prior.removesuffix('.xml')+'/Ext/Form.xml'
                   for canonical,prior in report.get('recovered_external_form_paths',{}).items()}
        index = replace_index(directory,source,{aliases.get(path,path):row for path,row in edits.items()})
    for path,(_,_,after) in edits.items():
        export_files.export_path(directory,path).write_bytes(after)
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
