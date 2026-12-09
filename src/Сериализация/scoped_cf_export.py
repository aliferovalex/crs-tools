"""Stock CF export over addressed records, without a complete source CF."""
from collections import Counter
from xml.etree import ElementTree as E
import configuration_export,export_coverage,ibcmd_backend,native_metadata as native
import native_predefined_reader,native_resource_references,native_streams
import object_view_context,repository_cache,resource_limits as limits
import xml_compare


def selected(executable,platform,image,oid,keys,plan,descriptions,*,kind,definition,expected_name=None,
             project_root=False,exact_streams=(),inverse_streams=(),declarations=None,native_owner_xml=None):
    """Use full CF discovery on just the addressed records and their context."""
    required={oid}|set(keys);members=dict(image)
    aggregate=oid+'.3' if kind=='AccumulationRegister' and oid+'.3' in keys else None
    if project_root:
        import native_collections
        if kind!='Configuration':raise ValueError('Scoped root projection requires a configuration declaration')
        members[oid]=native_collections.project_root_members(image[oid],oid,platform,image)
    versions=repository_cache.versions(members['versions'])
    versions={key:value for key,value in versions.items() if key in members or key==''}
    if not members.keys()<=versions.keys():raise ValueError('Scoped CF export lacks source version stamps')
    members['versions']=native.text_bytes([[native.atom(1),native.atom(len(versions))]+[
        atom for key,value in sorted(versions.items()) for atom in (native.atom(key,True),native.atom(value))]])
    with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=str(executable)),compiler_timeout_seconds=120),base_free=True) as compiler:
        source=compiler.work/'fragment.cf';target=compiler.work/'xml';ibcmd_backend.write_cf(source,members)
        report=compiler.export_configuration(source,target,platform)
        rows={}
        for row in report['export']['storage']['entries']:
            key=row['logical_key']
            if key in rows or key not in members:raise ValueError('Scoped CF export changed its input inventory')
            rows[key]=row
        if not required<=rows.keys():raise ValueError('Scoped CF export did not report every selected record')
        opaque_owner=(native_owner_xml is not None and bool(keys) and rows[oid]['disposition']=='opaque' and not rows[oid]['outputs'])
        routes=native_streams.routes(kind)
        for key in required:
            row=rows[key]
            if row['disposition']=='supported':continue
            if opaque_owner and key==oid:continue
            if row['disposition']=='opaque' and not row['outputs']:
                codec=routes.get('.'+key.partition('.')[2],{}).get('codec')
                if key==aggregate and native_resource_references.empty_aggregates(image[key]):continue
                if (kind=='Configuration' and codec=='CommandInterface'
                        and export_coverage.empty_command_interface(image[key])):continue
                if (kind=='ChartOfCalculationTypes' and codec=='Predefined'
                        and key==oid+native_predefined_reader.FAMILIES[kind][1]):
                    # The verified declaration and common coverage check below
                    # distinguish an empty stream from an omitted nonempty source.
                    continue
                if (codec=='Predefined' and key in inverse_streams
                        and not native_predefined_reader.read(image[key],kind)):continue
            raise ValueError('Scoped CF export did not support every selected record')
        physical={path.relative_to(target).as_posix():path for path in configuration_export.export_paths(target)}
        if len(physical)!=report['export']['files_written']:raise ValueError('Scoped CF export physical file inventory differs')
        if len(physical)>limits.get('export_files') or sum(path.stat().st_size for path in physical.values())>limits.get('export_total_bytes'):
            raise ValueError('Scoped CF export exceeds output limits')
        def read_output(name):
            path=physical.get(name)
            if path is None:raise ValueError('Scoped CF export has a missing output')
            if path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Scoped CF export file exceeds limit')
            return path.read_bytes()
        outputs=export_coverage.companion_outputs({key:row['outputs'] for key,row in rows.items()},physical,read_output)
        if declarations:
            claims=Counter(name for names in outputs.values() for name in names)
            for key,(path,child_kind,name) in declarations.items():
                row=rows.get(key,{})
                if row.get('disposition')!='supported' or not row.get('outputs'):
                    raise ValueError('Scoped CF export omitted a proven child declaration: '+path)
                if row['outputs']!=[path] or claims[path]!=1:
                    raise ValueError('Scoped CF child declaration differs from proven path or ownership: '+path)
                raw=read_output(path)
                xml_compare.document(raw.decode('utf-8-sig'))
                export_coverage.declaration_node(E.fromstring(raw),key,child_kind,name)
        files={};owners={}
        for key in required:
            for name in outputs[key]:
                if name in owners:raise ValueError('Scoped CF export has an ambiguous selected output')
                owners[name]=key;files[name]=read_output(name)
                if xml_compare.xml_source_file(name):xml_compare.document(files[name].decode('utf-8-sig'))
        if native_owner_xml is not None and any(set(outputs[key]) & files.keys() for key in outputs.keys()-required):
            raise ValueError('Scoped CF resource has a competing output owner')
        if opaque_owner:
            xml_compare.document(native_owner_xml.decode('utf-8-sig'))
            node=export_coverage.declaration_node(E.fromstring(native_owner_xml),oid,kind,expected_name)
            declared={}
        else:
            if rows[oid]['outputs']!=[definition]:raise ValueError('Scoped CF declaration path differs')
            node=export_coverage.declaration_node(E.fromstring(files[definition]),oid,kind,expected_name)
            files[definition]=object_view_context.bind_children(files[definition],oid,plan['collections'],descriptions)
            declared={definition:oid}
        record=dict(id=oid,kind=kind,path=definition,node=node)
        bindings=export_coverage.require_complete_export({key:image[key] for key in required},{oid:record},files,
                                                        exact_streams=exact_streams)
        if owners!={**declared,**bindings}:raise ValueError('Scoped CF export changed native file ownership')
        return files
