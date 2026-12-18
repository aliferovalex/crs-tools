"""Recover verified two-column calculation links around the stock XML exporter."""

from pathlib import Path, PurePosixPath
import tempfile
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_coverage
from crs_tools.exports.export_snapshot import write_files
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import metadata_identifiers
from crs_tools.exports import module_asset_export
from crs_tools.exports import export_files
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_predefined_reader as predefined
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


KIND = 'ChartOfCalculationTypes'
SUFFIX = predefined.FAMILIES[KIND][1]
P = xml_compare.PREDEF
FOLDER = metadata_structure.folder(KIND)
LINK_SECTIONS = ('Base', 'Leading')
EMPTY_TABLE = ('{"#",'+metadata_identifiers.value_type_id('PredefinedCalculationTable')+
               ',{9,{0},{2,0,{1,0},-1,-1},{0,0}}}')


def plan_path(entries, owner, declarations):
    if owner in declarations:
        return PurePosixPath(declarations[owner].path)
    row=entries.get(owner,{})
    outputs=row.get('outputs',())
    if row.get('disposition')!='supported' or len(outputs)!=1:
        return None
    name=PurePosixPath(outputs[0])
    return name if name.parent==PurePosixPath(FOLDER) and name.suffix=='.xml' else None


def read_output(directory, name):
    path=export_files.export_path(directory,str(name))
    if not path.is_file() or path.stat().st_size>limits.get('export_file_bytes'):
        raise ValueError('Missing or oversized calculation export file: '+str(name))
    return path.read_bytes()


def names_for_plan(entries, read, directory, owner, declarations):
    path=plan_path(entries,owner,declarations)
    key=owner+SUFFIX
    if path is None or key not in entries:
        return {}
    if owner not in declarations:
        root=ET.fromstring(read_output(directory,path))
        export_coverage.declaration_node(root,owner,KIND,path.stem)
    body=native.Parser(read(owner).decode('utf-8-sig')).documents()
    native_identity.common_identity(body,owner,path.stem)
    values=predefined.read(read(key),KIND)
    return {(owner,identity):f'{KIND}.{path.stem}.{name}' for name,identity in values.items()}


def restore_xml(raw, items, names):
    text=raw.decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes=xml_namespaces.parse(text)
    xsi=root.get(xml_qnames.XSI+'type')
    if (root.tag!=P+'PredefinedData' or xsi is None
            or xml_qnames.qname(xsi,scopes[root])!=(P[1:-1],'CalculationTypePredefinedItems')
            or len(root)!=len(items)):
        raise ValueError('Projected XML is not the selected predefined calculation resource')
    for row,(identity,name,tables) in zip(root,items):
        if row.tag!=P+'Item' or row.get('id')!=identity or row.findtext(P+'Name')!=name:
            raise ValueError('Projected calculation item identity or order differs from native rows')
        for section in (*LINK_SECTIONS,'Displaced'):
            links=tables.get(section,(None,()))[1]
            refs=[names[pair] for pair in links]
            matches=row.findall(P+section)
            if len(matches)>1:
                raise ValueError('Duplicate projected calculation section: '+section)
            existing=matches[0] if matches else None
            observed=[]
            if existing is not None:
                if (existing.attrib or (existing.text or '').strip() or any(child.tag!=P+'CalculationType'
                        or child.attrib or len(child) or (child.tail or '').strip() for child in existing)):
                    raise ValueError('Unknown projected calculation section: '+section)
                observed=[child.text for child in existing]
            if section=='Displaced':
                if observed!=refs:raise ValueError('Projected displaced references differ from native identities')
            elif observed:
                raise ValueError('Temporary projection retained a two-column calculation link')
            elif refs:
                if existing is None:existing=ET.SubElement(row,P+section)
                for reference in refs:
                    ET.SubElement(existing,P+'CalculationType').text=reference
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def project_stream(raw, items):
    """Hide the two-column collections the stock exporter cannot read."""
    edits=[(cell.start,cell.end,EMPTY_TABLE) for _,_,tables in items
           for section,(cell,links) in tables.items() if section in LINK_SECTIONS and links]
    return splice(raw,raw.decode('utf-8-sig'),edits) if edits else None


def project_xml(raw):
    text=raw.decode('utf-8-sig')
    xml_compare.document(text)
    root,scopes=xml_namespaces.parse(text)
    for row in root.findall(P+'Item'):
        for section in LINK_SECTIONS:
            for slot in row.findall(P+section):
                row.remove(slot)
    return xml_namespaces.render(root,text,scopes).encode('utf-8')


def opaque_calculation_entries(entries, declarations=None):
    declarations=declarations or {}
    return {key:key[:-len(SUFFIX)] for key,row in entries.items() if key.endswith(SUFFIX)
            and row['disposition']=='opaque' and not row['outputs']
            and row['logical_name']==key and row['part_count']==1 and plan_path(entries,key[:-len(SUFFIX)],declarations)}


def projection_inputs(entries, selected, directory, read, declarations=None):
    """Bind projected native rows to the same declaration and their verified names."""
    prepared={};updates={};providers={};declarations=declarations or {}
    for key,owner in selected.items():
        raw=read(key)
        try:items=predefined.calculation_items(raw,owner)
        except ValueError:continue
        projected=project_stream(raw,items)
        if projected is None:continue
        links={pair for _,_,tables in items for _,values in tables.values() for pair in values}
        for plan in sorted({plan for plan,_ in links}-providers.keys()):
            try:providers[plan]=names_for_plan(entries,read,directory,plan,declarations)
            except (ValueError,ET.ParseError):providers[plan]={}
        names={pair:providers[pair[0]][pair] for pair in links if pair in providers[pair[0]]}
        if names.keys()!=links:continue
        path=str(plan_path(entries,owner,declarations).with_suffix('')/'Ext/Predefined.xml')
        prepared[key]=(path,items,names)
        updates[key]=projected
    return prepared,updates


def projected_outputs(prepared, entries, read):
    recovered={}
    for key,(path,items,names) in prepared.items():
        matched=[row for row in entries if row['logical_key']==key]
        if len(matched)!=1 or matched[0]['disposition']!='supported':continue
        row=matched[0]
        if (row['logical_name']!=key or row['part_count']!=1 or row['outputs']!=[path]
                or sum(path in row['outputs'] for row in entries)!=1):
            raise ValueError('Projected calculation data changed its native file ownership')
        recovered[key]=(path,restore_xml(read(path),items,names))
    return recovered


def supplement(compiler, source, directory, platform, report, *, indexed):
    from crs_tools.formats.cf_records import open_cf_records, replace_records

    exported=report.get('export',{})
    storage=exported.get('storage',{})
    entries={row['logical_key']:row for row in storage.get('entries',())}
    selected=opaque_calculation_entries(entries)
    if not selected:
        return report
    directory=Path(directory).resolve()
    if (report.get('command')!='export' or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=directory):
        raise ValueError('Calculation export report belongs to another CF or directory')

    with open_cf_records(source,file_backed=True) as read:
        prepared,updates=projection_inputs(entries,selected,directory,lambda key:read(key)[1])
        if not prepared:return report
        versions=cf_versions.versions(read('versions')[1]) if indexed else None

    with tempfile.TemporaryDirectory(prefix='calculation-xml-',dir=compiler.work) as temporary:
        work=Path(temporary);projection=work/'projection.cf';output=work/'xml'
        replace_records(source,projection,updates,file_backed=True)
        projected=compiler._stock_export(projection,output,platform,allow_partial=True,indexed=False)
        recovered=projected_outputs(prepared,projected['export']['storage']['entries'],lambda path:read_output(output,path))

    if recovered:
        claimed={name.casefold() for row in entries.values() for name in row['outputs']}
        files={path:raw for path,raw in recovered.values()}
        if len({path.casefold() for path in files})!=len(recovered) or any(path.casefold() in claimed for path in files):
            raise ValueError('Recovered calculation files conflict with the original export')
        for path in files:export_files.export_path(directory,path)
        index=module_asset_export.index_additions(directory,source,recovered,versions) if indexed else None
        write_files(directory,files,exclusive=True)
        if index is not None:
            path,text=index;path.write_text(text,encoding='utf-8')
        for key,(path,_) in recovered.items():
            entries[key].update(disposition='supported',outputs=[path],message='Recovered verified native calculation links')
        storage['opaque']-=len(recovered)
        storage['supported']+=len(recovered)
        exported['files_written']+=len(recovered)
    return report
