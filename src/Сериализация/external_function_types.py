"""Restore named return types omitted by the external source exporter."""

from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import bootstrap_context
import compiled_graph
import configuration_export
import export_coverage
import metadata_identifiers
import metadata_type_references
import metadata_type_sets
import module_asset_export
import native_collections
import native_metadata as native
import native_object_profiles
import native_references
import native_tabular
import resource_limits
import xml_compare
import xml_namespaces
import xml_type_text


Q = configuration_export.Q
TYPE = Q+'Properties/'+Q+'Type/'
TYPE_ID = xml_type_text.Q+'TypeId'
FOLDER = configuration_export.folder('ExternalDataSource')


def positions(root, oid):
    owner = export_coverage.declaration_node(root,oid,'ExternalDataSource')
    return [function.findall(TYPE+TYPE_ID) for function in owner.findall(Q+'ChildObjects/'+Q+'Function')]


def recover(raw, oid, read_body, resolve):
    text = raw.decode('utf-8-sig')
    root,scopes = xml_namespaces.parse(text)
    fields = positions(root,oid)
    wanted = {compiled_graph.identifier(node.text) for group in fields for node in group}
    if not wanted:
        return raw
    names = {identity:alias for alias,identity in metadata_type_sets.profile().items() if identity in wanted}
    names.update(resolve(wanted-names.keys()))
    if not names:
        return raw
    body = read_body()
    members,_ = bootstrap_context.external_function_declarations(raw,oid)
    _,collection = native_collections.external_function_block(body,oid,len(members))
    for row,(identity,name),group in zip(collection[2:],members,fields):
        compiled_graph.common_identity(row,identity,name)
        types = metadata_type_references.type_ids(row[0][1][1][2])
        for node in group:
            identity = compiled_graph.identifier(node.text)
            if identity not in types:
                raise ValueError('External function XML type is missing from its native row')
            alias = names.get(identity)
            if alias is None:
                continue
            node.tag = xml_type_text.Q+('TypeSet' if metadata_type_sets.is_set(alias) else 'Type')
            node.text = alias
            node.set('xmlns:cfg',xml_type_text.CONFIG_NAMESPACE)
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def record_aliases(wanted, frames, image, platform, selector):
    """Resolve named type identities directly from a pinned addressable view."""
    names = {}
    needles = [identity.encode() for identity in wanted]
    if not needles:
        return names
    kinds = metadata_identifiers.class_labels()
    for oid,frame in frames.items():
        if oid not in image:
            continue
        kind = kinds.get(native.val(frame[2]))
        if kind not in native_object_profiles.profiles() or not native_object_profiles.reference_types(kind):
            continue
        raw = image[oid]
        if not any(needle in raw for needle in needles):
            continue
        local = native.val(frame[9])
        layout = native_object_profiles.layout(kind,platform)
        ids = native_references.generated_ids(raw,SimpleNamespace(object_id=oid,name=local),layout)
        categories = layout.get('generated_categories',('Object','Ref','Selection','List','Manager'))
        selected = [(category,identity) for category,identity in zip(categories,ids[::2]) if identity in wanted]
        if selected:
            path = '.'.join(selector(oid).split('.')[1::2])
            for category,identity in selected:
                add_alias(names,identity,'cfg:'+native_object_profiles.generated_name(kind,category,path))
        if kind in native_tabular.kinds():
            native_body = native.Parser(raw.decode('utf-8-sig')).documents()[0]
            tabular = native_tabular.generated_types(native_body,kind,SimpleNamespace(object_id=oid,name=local),
                native_references.feature_ids(frame))
            for section,values in tabular.items():
                for category,identity in zip(('TabularSection','TabularSectionRow'),values[::2]):
                    if identity in wanted:
                        add_alias(names,identity,'cfg:'+native_object_profiles.generated_name(kind,category,local+'.'+section))
    return names


def add_alias(names, identity, alias):
    if names.setdefault(identity,alias)!=alias:
        raise ValueError('External function return type has ambiguous owners: '+identity)


def declaration_aliases(wanted, definitions, read_body):
    names = {}
    for oid,node in definitions:
        selected = [(alias,identity) for alias,identity in compiled_graph.generated_type_aliases(dict(node=node)).items()
                    if identity in wanted]
        if not selected:
            continue
        body = native.Parser(read_body(oid).decode('utf-8-sig')).documents()
        compiled_graph.common_identity(body,oid)
        if not {identity for _,identity in selected}<=compiled_graph.atoms(body):
            raise ValueError('External function return type is absent from its native provider')
        for alias,identity in selected:
            add_alias(names,identity,alias)
    return names


def verify_bindings(xml, oid, body, hints, index):
    """Treat the inverse export as a lookup hint, never as proof of the owner."""
    def resolve(wanted):
        if wanted != hints.keys() or any(index.reference(alias)[0] != value for value,alias in hints.items()):
            raise ValueError('External function return type differs from its verified provider')
        return hints

    raw = xml.encode()
    if recover(raw,oid,lambda:body,resolve)==raw:
        raise ValueError('Unconfirmed external function return type')


def matches_legacy(path, expected, actual, oid, read_body, resolve):
    """Compare older ibcmd XML containing raw TypeIds to verified named XML."""
    if expected is None or actual is None or b'TypeId' not in expected:
        return False
    recovered = recover(expected,oid,read_body,resolve)
    return recovered!=expected and xml_compare.file_equal(path,recovered,actual)


def supplement(source, directory, report, *, indexed):
    import cf_records
    from calculation_form_export import replace_index

    directory = Path(directory).resolve()
    entries = report.get('export',{}).get('storage',{}).get('entries',())
    declarations = [(row['logical_key'],name) for row in entries
                    if row['disposition']=='supported' and row['part_count']==1
                    and row['logical_name']==row['logical_key'] and '.' not in row['logical_key']
                    for name in row['outputs'] if name.endswith('.xml') and '/Ext/' not in name]
    sources = [(oid,name) for oid,name in declarations if PurePosixPath(name).parent==PurePosixPath(FOLDER)]
    if not sources:
        return
    if (report.get('command')!='export' or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=directory):
        raise ValueError('External functions were exported from another CF or directory')

    def read_xml(name):
        path = module_asset_export.export_path(directory,name)
        if path.stat().st_size>resource_limits.get('export_file_bytes'):
            raise ValueError('Oversized external function type declaration: '+name)
        return path.read_bytes()

    pending = []
    wanted = set()
    for oid,name in sources:
        raw = read_xml(name)
        ids = {compiled_graph.identifier(node.text) for group in positions(ET.fromstring(raw),oid) for node in group}
        if ids:
            wanted.update(ids)
            pending.append((oid,name,raw))
    if not pending:
        return

    edits = {}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        needles = [value.encode() for value in wanted-set(metadata_type_sets.profile().values())]

        def candidate_definitions():
            for provider,path in declarations:
                raw = read_xml(path)
                if not any(needle in raw for needle in needles):
                    continue
                metadata = ET.fromstring(raw)
                if metadata.tag!=Q+'MetaDataObject' or len(metadata)!=1 or metadata[0].get('uuid')!=provider:
                    continue
                yield provider,metadata[0]

        names = declaration_aliases(wanted,candidate_definitions(),lambda key:read(key)[1]) if needles else {}
        if names:
            report['crs_external_function_types'] = names
        for oid,name,before in pending:
            after=recover(before,oid,lambda:read(oid)[1],lambda keys:{key:names[key] for key in keys&names.keys()})
            if after!=before:
                edits[name]=(oid,before,after)
    index = replace_index(directory,source,edits) if edits and indexed else None
    for name,(_,_,after) in edits.items():
        module_asset_export.export_path(directory,name).write_bytes(after)
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
