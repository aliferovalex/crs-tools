"""Shared complete-export versions and safe snapshot file writing."""
from pathlib import Path
import re
from xml.etree import ElementTree as E
import configuration_export as export
import repository_metadata
import resource_limits as limits


def version_map(files):
    raw=files.get('ConfigDumpInfo.xml')
    if raw is None or b'<!DOCTYPE' in raw.upper():raise ValueError('XML baseline needs ConfigDumpInfo.xml')
    root=E.fromstring(raw)
    if root.tag!=export.D+'ConfigDumpInfo' or root.get('format')!='Hierarchical':raise ValueError('Only hierarchical XML is supported')
    result={}
    for row in root.iter(export.D+'Metadata'):
        value=row.get('configVersion')
        if value is None:continue
        oid=row.get('id')
        if not oid or oid in result or not re.fullmatch('[0-9a-fA-F]{40}',value):raise ValueError('Invalid XML versions')
        result[oid]=value.lower()
    return result


def expected_versions(state):
    from repository_cache import record_versions

    return {key:repository_metadata.wire_version(repository_metadata.compiler_uuid(value))
            for key,value in record_versions(state['objects']).items()}


def check_versions(actual,wanted,permitted=(),*,error):
    unexpected=actual.keys()-wanted.keys()
    missing=wanted.keys()-actual.keys()-set(permitted)
    changed={key for key in actual.keys()&wanted.keys() if actual[key]!=wanted[key]}
    if unexpected or missing or changed:
        raise ValueError(error+': '+min(unexpected|missing|changed))


def verify_complete_versions(files,state,bindings,*,error):
    from partial_vendor_support import permitted_version_gap
    check_versions(version_map(files),expected_versions(state),permitted_version_gap(bindings),error=error)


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
