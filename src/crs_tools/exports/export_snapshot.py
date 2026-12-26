"""Shared complete-export versions and safe snapshot file writing."""
from pathlib import Path
import re
from xml.etree import ElementTree as E
from crs_tools.changes import xml_compare
from crs_tools.formats.xml_qnames import DUMP_INFO, MD
from crs_tools.compiler.export_xml import metadata_xml
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.repository.cf_versions import expected_versions
from crs_tools.runtime import resource_limits as limits


def version_map(files):
    return parse_inventory(files.get('ConfigDumpInfo.xml'))[1]


def parse_inventory(raw):
    """Validate a hierarchical inventory once and share its root with XML consumers."""
    if raw is None or b'<!DOCTYPE' in raw.upper():raise ValueError('XML baseline needs ConfigDumpInfo.xml')
    root=E.fromstring(raw)
    if root.tag!=DUMP_INFO+'ConfigDumpInfo' or root.get('format')!='Hierarchical':raise ValueError('Only hierarchical XML is supported')
    result={}
    for row in root.iter(DUMP_INFO+'Metadata'):
        value=row.get('configVersion')
        if value is None:continue
        oid=row.get('id')
        if not oid or oid in result or not re.fullmatch('[0-9a-fA-F]{40}',value):raise ValueError('Invalid XML versions')
        result[oid]=value.lower()
    return root, result


def check_versions(actual,wanted,permitted=(),*,error):
    unexpected=actual.keys()-wanted.keys()
    missing=wanted.keys()-actual.keys()-set(permitted)
    changed={key for key in actual.keys()&wanted.keys() if actual[key]!=wanted[key]}
    if unexpected or missing or changed:
        raise ValueError(error+': '+min(unexpected|missing|changed))


def verify_complete_versions(files,state,bindings,*,error,root_feature=None):
    from crs_tools.exports.partial_vendor_support import permitted_version_gap
    permitted=permitted_version_gap(bindings)
    if root_feature:
        key=root_feature['key']
        if (not key.endswith('.d') or any(root_feature[k]!=state[k] for k in ('root_id','generation','repository_version'))
                or state['objects'][state['root_id']]['externals'].get(key)!=root_feature['version']
                or state['entries'].get(key)!=root_feature['sha256']):
            raise ValueError('Root feature does not match the native snapshot')
        permitted.add(key)
    check_versions(version_map(files),expected_versions(state),permitted,error=error)


def write_files(directory,files,*,exclusive=False,file_backed=False,transform=None):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    space=limits.OutputSpace(directory,purpose='XML export') if file_backed else None
    total_budget=limits.get('export_total_bytes',file_backed=True) if file_backed else None
    transformed_file_budget=limits.get('export_file_bytes',file_backed=file_backed) if transform is not None else None
    count_budget=limits.get('export_files',file_backed=True) if file_backed else None
    if count_budget is not None and len(files)>count_budget:raise ValueError('XML snapshot exceeds export_files')
    total=0
    for name,raw in files.items():
        path=directory/name
        if Path(name).is_absolute() or '..' in Path(name).parts or directory.resolve() not in path.resolve().parents:raise ValueError('Invalid XML output path')
        if transform is not None:
            raw=transform(name,raw)
            if transformed_file_budget is not None and len(raw)>transformed_file_budget:
                raise ValueError('Oversized XML snapshot file: '+name)
        if space:
            total+=len(raw)
            if total_budget is not None and total>total_budget:raise ValueError('Oversized XML snapshot')
            space.consume(len(raw))
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb' if exclusive else 'wb') as output:output.write(raw)


def write_bootstrap_source(directory,files,*,form_paths=None):
    """Write a temporary compiler tree without changing the source mapping."""
    forms={name for name in files if name.endswith('/Ext/Form.xml')} if form_paths is None else form_paths
    staged={name:xml_compare.stage_form_source(name,raw) if name in forms else raw for name,raw in files.items()}
    write_files(directory,staged,exclusive=True)


def xml_records(files):
    records={}
    for path,raw in files.items():
        if not xml_compare.xml_source_file(path):continue
        root=E.fromstring(raw)
        if root.tag!=MD+'MetaDataObject' or len(root)!=1:continue
        node=root[0];oid=node.get('uuid')
        name=node.findtext(MD+'Properties/'+MD+'Name')
        records[oid]=dict(id=oid,kind=node.tag.removeprefix(MD),name=name,path=path,node=node,
                          xml_version=root.get('version'))
    return records


def frozen_declarations(data,frozen,owners,*,known=None):
    """Reuse only declarations verified against the same snapshot in this pass."""
    records = {}
    for oid in owners:
        if known and oid in known:
            records[oid] = known[oid]
            continue
        definition = data['objects'][oid]['definition']
        if definition:
            path = definition['path']
            node = metadata_xml(frozen_bytes(frozen,path,data['files'][path]),oid)
            records[oid] = dict(id=oid,**definition,node=node)
    return records
