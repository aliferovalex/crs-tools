"""Recover whole root resources using ibcmd's configuration module discovery."""
from pathlib import Path
import tempfile
from xml.etree import ElementTree as ET

from crs_tools.exports.export_files import export_paths
from crs_tools.exports import export_coverage
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import standalone_exchange
from crs_tools.changes import xml_compare


DECODER_MODULE='Ext/SessionModule.bsl'


def supplement(compiler,source,directory,platform,report,*,recover_standalone=True):
    from crs_tools.formats import cf_records
    from crs_tools.exports.export_snapshot import write_files

    storage=report.get('export',{}).get('storage',{});rows=storage.get('entries',[])
    routes=native_streams.routes('Configuration')
    codecs={'Picture','StandaloneContent'} if recover_standalone else {'Picture'}
    omitted={row['logical_key']:row for row in rows if row['part_count']==1 and row['disposition']=='opaque'
        and not row['outputs'] and routes.get('.'+row['logical_key'].partition('.')[2],{}).get('codec') in codecs}
    if not omitted:return report
    if (report.get('command')!='export' or Path(report.get('input','')).resolve()!=Path(source).resolve()
            or Path(report.get('output_dir','')).resolve()!=Path(directory).resolve()):
        raise ValueError('Root resource export report belongs to another CF or directory')
    try:
        root=str(cf_records.root_identity(cf_records.read_records(source,{'root'})['root']))
        saved=cf_records.read_records(source,{root,'versions'})
        docs=native.Parser(saved[root].decode('utf-8-sig')).documents()
        feature=reader.contained_objects(docs,root,platform).get(reader.ROOT_FEATURE_CLASS)
    except (ValueError,IndexError):
        # An unrecognised root layout cannot establish the source owner.
        return report
    if feature is None:return report
    requested={key:routes['.'+key.partition('.')[2]] for key in omitted if key.partition('.')[0]==feature}
    if not requested:return report
    versions=cf_versions.versions(saved['versions'])
    if any(feature+suffix in versions for suffix,route in routes.items() if route['codec']=='Module'):
        return report
    if not requested.keys()<=versions.keys():raise ValueError('Missing source root resource version')

    with tempfile.TemporaryDirectory(prefix='root-asset-export-',dir=compiler.work) as folder:
        output=Path(folder)/'xml'
        updated=decoder_export(compiler,source,platform,output,root,feature,saved)
        by_key={}
        claims={}
        for row in updated['export']['storage']['entries']:
            key=row['logical_key']
            if key in by_key:raise ValueError('Duplicate root decoder export record')
            by_key[key]=row
            for path in row['outputs']:claims.setdefault(path,set()).add(key)
        if not requested.keys()<=by_key.keys():raise ValueError('Root decoder export lost its source record')
        restored={}
        for key,route in requested.items():
            row=by_key[key]
            if row['disposition']!='supported':continue
            if row['logical_name']!=key or row['part_count']!=1:
                raise ValueError('Root decoder export changed the source record')
            bundle=read_bundle(output,route,row['outputs'])
            if any(claims.get(path,set())-{key} for path in bundle):
                raise ValueError('Root decoder export files have a competing owner')
            restored[key]=bundle

    if not restored:return report
    files={path:raw for bundle in restored.values() for path,raw in bundle.items()}
    claimed={path for row in rows for path in row['outputs']}
    if files.keys() & claimed or len(files)!=sum(map(len,restored.values())):
        raise ValueError('Recovered root resource conflicts with the original export')
    write_files(directory,files,exclusive=True)
    for key,bundle in restored.items():
        omitted[key].update(disposition='supported',outputs=list(bundle),message='Recovered resource with temporary root decoder context')
    storage['opaque']-=len(restored);storage['supported']+=len(restored)
    report['export']['files_written']+=len(files)
    return report


def decoder_export(compiler,source,platform,output,root,feature,saved):
    from crs_tools.changes.bootstrap_ancestors import root_context_inputs
    from crs_tools.formats import cf_records
    from crs_tools.formats import module_stream
    from crs_tools.exports.export_snapshot import write_files

    work=output.parent;inputs=work/'context';module_cf=work/'module.cf'
    context=dict(root_id=root,objects={root:{}})
    _,files=root_context_inputs(context,saved[root],platform,{DECODER_MODULE:b''},with_dependencies=False)
    write_files(inputs,files,exclusive=True)
    compiler.execute('cf','bootstrap',inputs,module_cf,'--platform',platform,'--base-free')
    compiled=cf_versions.versions(cf_records.read_records(module_cf,{'versions'})['versions'])
    suffix,=(suffix for suffix,route in native_streams.routes('Configuration').items() if route['path']==DECODER_MODULE)
    module=feature+suffix
    raw=cf_records.read_records(module_cf,{module})[module]
    if export_coverage._module(raw)!='' or not module_stream.default_module_companions(module_stream.module_companions(raw)):
        raise ValueError('Root decoder context module is not empty')
    verification=work/'verification.cf'
    versions=standalone_exchange.version_record(saved['versions'],module,compiled[module])
    cf_records.replace_records(source,verification,{module:raw,'versions':versions},file_backed=True)
    return compiler.export_configuration(verification,output,platform,allow_partial=True,recover_configuration_assets=False)


def read_bundle(output,route,reported):
    def read(name):
        path=output/name
        if (path.is_symlink() or output.resolve() not in path.resolve().parents or not path.is_file()
                or path.stat().st_size>limits.get('export_file_bytes')):
            raise ValueError('Missing, unsafe or oversized root decoder output: '+name)
        return path.read_bytes()

    name=route['path'];raw=read(name);files={name:raw}
    xml_compare.document(raw.decode('utf-8-sig'))
    if route['codec']=='StandaloneContent':
        if standalone_exchange.settings(raw)[0].tag!=standalone_exchange.Q+'StandaloneContent':
            raise ValueError('Unexpected standalone XML from root decoder context')
    else:
        node=ET.fromstring(raw)
        if node.tag!='{http://v8.1c.ru/8.3/xcf/extrnprops}ExtPicture':
            raise ValueError('Unexpected root picture XML')
        paths=[native_asset_owners.asset_component(child.text) for child in node.iter(export_coverage.XR+'Abs')]
        if len(paths)!=1:raise ValueError('Root picture requires one declared binary file')
        folder=Path(name).with_suffix('');companion=(folder/paths[0]).as_posix()
        picture_dir=output/folder
        if not picture_dir.is_dir() or picture_dir.is_symlink():raise ValueError('Root picture binary directory is missing or unsafe')
        physical={path.relative_to(output).as_posix() for path in export_paths(picture_dir)}
        if physical!={companion}:raise ValueError('Root picture binary inventory differs from its XML')
        files[companion]=read(companion)
    if name not in reported or len(set(reported))!=len(reported) or not set(reported)<=files.keys():
        raise ValueError('Root decoder report differs from the resource bundle')
    return files
