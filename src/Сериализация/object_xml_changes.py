"""Selected-object XML export through ibcmd-rs; no native property decoder."""
import base64
import json
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from xml.etree import ElementTree as E

import external_data
import external_dependencies
from export_coverage import declaration_node
import history_xml_cache
import metadata_context
import metadata_identifiers
import native_configuration_reader
import native_metadata as s
import object_changes
import repository_cache
import object_view_context
import platform_profiles
import native_streams
import serialization_context
import standalone_exchange
import xml_compare


class ExportUnavailable(ValueError):
    pass


def rows(encoded_snapshots, oid, *, declaration_only=False):
    image, records, metadata = {}, {}, {}
    for encoded in encoded_snapshots:
        packed = s.decode_storage(encoded)
        raw, _ = s.read_record(packed, 12)
        m = s.Parser(raw.decode('utf-8-sig')).documents()[0]
        key = str(uuid.UUID(s.val(m[1])))
        row = external_data.extract_many(packed, {key}, partial_externals=declaration_only or key!=oid)[key]
        if key in metadata:
            raise ValueError('Duplicate context object')
        metadata[key] = m
        image[key] = s.inflate(base64.b64decode(row['data'], validate=True))
        refs = {s.val(m[11][i]): s.val(m[11][i+1]) for i in range(1, len(m[11]), 2)}
        records[key] = dict(local=s.val(m[8]), externals=refs)
        for stream in row['externals']:
            if stream['name'] in image:
                raise ValueError('Duplicate context stream')
            image[stream['name']] = s.inflate(base64.b64decode(stream['data'], validate=True))
    return native_rows(image,metadata,records,oid)


def metadata_name(metadata,oid):
    """Canonical compiler selector from coherent ownership descriptors."""
    labels = metadata_identifiers.class_labels()
    visited = set()
    def full_name(key):
        if key in visited:
            raise ValueError('Cyclic snapshot ownership')
        visited.add(key)
        if key not in metadata:
            raise ExportUnavailable('Missing ancestor snapshot: '+key)
        m = metadata[key]; kind = labels.get(s.val(m[2])); name = s.val(m[9]); parent = s.val(m[3])
        if kind is None:
            raise ExportUnavailable('Unknown metadata class: '+s.val(m[2]))
        if parent == s.ZERO:
            if kind != 'Configuration': raise ValueError('Root snapshot is not Configuration')
            return 'Configuration'
        if not re.fullmatch(r'[^\W\d]\w{0,79}', name, re.UNICODE):
            raise ValueError('Invalid object name in snapshot')
        owner = full_name(parent)
        if owner == 'Configuration': return kind+'.'+name
        if kind.endswith('Form'): kind = 'Form'
        elif kind.endswith('Template'): kind = 'Template'
        return owner+'.'+kind+'.'+name
    return full_name(oid)


def owned_template_parent(image,frames,oid,platform):
    """Prove a real schema-declared Template child before selecting its parent."""
    m=frames[oid];labels=metadata_identifiers.class_labels();kind=labels.get(s.val(m[2]),'')
    if kind=='CommonTemplate' or not kind.endswith('Template'):return None
    return stored_parent(image,frames,oid,platform)


def stored_parent(image,frames,oid,platform):
    """Prove a stored edge and common identity independently of compiler labels."""
    import metadata_structure,compiled_graph
    m=frames[oid];labels=metadata_identifiers.class_labels()
    parent=s.val(m[3])
    if parent not in frames or parent not in image or oid not in image:raise ExportUnavailable('Stored object or parent body is missing')
    parent_kind=labels.get(s.val(frames[parent][2]),'')
    rules=[row for row in metadata_structure.profile(parent_kind)['collections']
        if row['storage']=='stored_name' and row.get('item_class_id')==s.val(m[2])]
    plan=object_view_context.plan(image[parent],parent,parent_kind,platform)
    if len(rules)!=1 or not any(row['class_id']==s.val(m[2]) and oid in row['ids'] for row in plan['collections']):
        raise ExportUnavailable('Stored object is absent from its native parent collection')
    compiled_graph.common_identity(s.Parser(image[oid].decode('utf-8-sig')).documents(),oid,s.val(m[9]))
    return parent


def metadata_path(frames,oid):
    """Canonical whole XML path from the same proven ownership selector."""
    import configuration_export
    name=metadata_name(frames,oid)
    if name=='Configuration':return 'Configuration.xml'
    parts=name.split('.')
    return '/'.join(configuration_export.folder(parts[pos])+'/'+parts[pos+1] for pos in range(0,len(parts),2))+'.xml'


def native_rows(image,metadata,records,oid):
    """Build diagnostic row service records around verified bodies and identities."""
    if oid not in metadata:raise ValueError('Selected snapshot missing from context')
    roots=[key for key,m in metadata.items() if s.val(m[3])==s.ZERO]
    if len(roots)!=1:raise ExportUnavailable('Selected export requires one configuration root snapshot')
    root=roots[0];selected=metadata_name(metadata,oid)
    image['root'] = s.text_bytes([[s.atom(2), s.atom(root)]])
    image['version'] = b'{216,0}'
    image['versions'] = repository_cache.service_versions(image, records)
    return image, selected


def lookup_assets(image,frames):
    """Keep actual named-value rows, never extra output assets."""
    labels=metadata_identifiers.class_labels();result=set()
    for name in image:
        owner,separator,suffix=name.partition('.')
        if not separator or owner not in frames:continue
        kind=labels.get(s.val(frames[owner][2]))
        if kind is not None and native_streams.routes(kind).get('.'+suffix,{}).get('codec')=='Predefined':result.add(name)
    return result


def root_standalone(body, metadata, platform):
    """Find the standalone record in the verified common configuration feature."""
    streams={s.val(value) for value in metadata[11][1::2]}
    standalone={name for name in streams if name.endswith('.f')}
    if not standalone:return None
    root=s.val(metadata[1]);reader=native_configuration_reader
    docs=s.Parser(body.decode('utf-8-sig')).documents()
    feature=reader.contained_objects(docs,root,platform)[reader.ROOT_FEATURE_CLASS]
    key=feature+'.f'
    if standalone!={key} or feature not in native_streams.identities(metadata):
        raise ExportUnavailable('Standalone record has an unverified configuration owner')
    return key


def export(executable, platform, snapshots, oid, work, *, overrides=None, verify_form_owner=False,declaration_only=False,selected_assets=None,diagnostic_verifier=None,current_read=False):
    compiler_platform=platform_profiles.compiler_version(platform)
    supplied = snapshots.get('descriptions', {}) if isinstance(snapshots, dict) else {}
    native_input=snapshots.get('_native_input') if isinstance(snapshots,dict) else None
    snapshots = snapshots['snapshots'] if isinstance(snapshots, dict) else snapshots
    scoped_assets=None if selected_assets is None else set(selected_assets)
    if native_input is None:
        image, selected = rows(snapshots, oid,declaration_only=declaration_only or scoped_assets is not None)
        frames={}
        for encoded in snapshots:
            raw,_=s.read_record(s.decode_storage(encoded),12);m=s.Parser(raw.decode('utf-8-sig')).documents()[0]
            frames[s.val(m[1])]=m
    else:
        frames={key:docs[0] for key,docs in native_input['objects'].items()}
        records={key:row for key,row in native_input['versions'].items() if key in native_input['image']}
        image,selected=native_rows(dict(native_input['image']),frames,records,oid)
    read_root=current_read and selected=='Configuration' and not declaration_only
    standalone=None
    if read_root and scoped_assets is None:
        standalone=root_standalone(image[oid],frames[oid],platform)
        scoped_assets=set(serialization_context.external_versions(frames[oid][11]))
    if declaration_only:
        # A previously read typed resource may need dependencies whose
        # declarations are not loaded yet. Do not ask the compiler to decode
        # that unrelated payload while discovering those declarations.
        support=lookup_assets(image,frames)
        image={name:raw for name,raw in image.items() if '.' not in name or name in support}
    if scoped_assets is not None:
        if declaration_only or not scoped_assets<=image.keys():raise ValueError('Missing selected native assets')
        form=metadata_identifiers.class_labels().get(s.val(frames[oid][2]),'').endswith('Form')
        support={oid+'.0'} if form and oid+'.0' in image else set()
        support.update(lookup_assets(image,frames))
        image={name:raw for name,raw in image.items() if '.' not in name or name in scoped_assets|support}
    if overrides:
        if not overrides.keys()<=image.keys() or any(not isinstance(raw,bytes) for raw in overrides.values()):
            raise ValueError('Invalid selected export record overrides')
        image.update(overrides)
    descriptions = {key:dict(class_id=s.val(m[2]),parent_id=s.val(m[3]),name=s.val(m[9])) for key,m in frames.items()}
    for key, value in supplied.items():
        if key in descriptions and descriptions[key] != value: raise ValueError('Context names differ from snapshot metadata')
        descriptions[key] = value
    kind = selected.split('.')[-2] if '.' in selected else selected
    context_plan = object_view_context.plan(image[oid], oid, kind, platform)

    def cf_fragment(keys,*,project_root=False,exact_streams=(),inverse_streams=(),declarations=None):
        import scoped_cf_export
        return scoped_cf_export.selected(executable,platform,image,oid,keys,context_plan,descriptions,
            kind=kind,definition=metadata_path(frames,oid),expected_name=s.val(frames[oid][9]) if kind!='Configuration' else None,
            project_root=project_root,exact_streams=exact_streams,inverse_streams=inverse_streams,declarations=declarations)

    if scoped_assets is not None and (
            kind=='Configuration' and (read_root or any(native_streams.routes(kind).get('.'+key.partition('.')[2],{}).get('codec')
                in ('HomePageWorkArea','ClientApplicationInterface','StandaloneContent','CommandInterface','Picture') for key in scoped_assets))
            or kind=='AccumulationRegister' and oid+'.3' in scoped_assets):
        # Full CF discovery uses the same rows and resolves aggregate names.
        # The root needs only the registrations with available bodies for this export.
        files=cf_fragment(scoped_assets,project_root=kind=='Configuration')
        if standalone is not None:
            path=standalone_exchange.PATH
            files[path]=standalone_exchange.restore_settings(files[path],image[standalone],oid,context_plan['collections'],descriptions)
        return files
    parent=owned_template_parent(image,frames,oid,platform)
    converter_oid=parent if parent is not None else oid
    converter_selected=metadata_name(frames,converter_oid)
    source = work/'rows'; target = work/'xml'; source.mkdir(parents=True)
    for name, raw in image.items():
        # All native names are UUIDs with optional suffixes, or service names.
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or name in ('.', '..'):
            raise ValueError('Unsafe native row name')
        (source/(name+'__part0.bin')).write_bytes(s.compress(raw))
    # objects export is explicitly a diagnostic/partial converter in ibcmd-rs.
    # Require independent scoped asset coverage before accepting its file map.
    try:
        checked = subprocess.run([str(executable), 'mssql-dump-config', '--rows-dir', str(source),
                                  '--output-dir', str(work/'validation'), '--object', converter_selected,
                                  '--extract-metadata-xml', '--extract-module-text', '--no-binary-rows',
                                  '--platform', compiler_platform],
                                 capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ExportUnavailable('ibcmd selected-object validation timed out') from None
    if checked.returncode:
        raise ExportUnavailable('ibcmd rejected complete source assets: '+
                                (checked.stderr or checked.stdout).decode('utf-8', errors='replace')[:2000])
    try: validation = json.loads(checked.stdout.decode('utf-8-sig'))
    except (ValueError, UnicodeError): raise ExportUnavailable('Invalid ibcmd validation report') from None
    tables = validation.get('tables', [])
    if len(tables) != 1: raise ExportUnavailable('Missing scoped compiler coverage')
    coverage = tables[0].get('source_assets', {})
    template_misses=set()
    affected_rows=coverage.get('affected_assets',[])
    family_code='source_asset.discovery.metadata_decode_miss.family'
    for row in affected_rows:
        key=row.get('source_row_id')
        if row.get('code')==family_code and row.get('classification')=='source_asset_candidate_missing' and key in image and key in frames:
            if owned_template_parent(image,frames,key,platform) is not None:template_misses.add(key)
    template_discovery_complete=(bool(template_misses) and len(affected_rows)==len(template_misses)
        and coverage.get('reasons')=={family_code:len(template_misses)} and coverage.get('missing')==len(template_misses)
        and coverage.get('expected')==coverage.get('emitted',0)+len(template_misses)
        and not any(coverage.get(key,0) for key in ('opaque','opaque_property_count')))
    owner_verified=False
    if (verify_form_owner and coverage.get('status')=='unknown'
            and coverage.get('reasons')=={'source_asset.form_owner_resolution.uncertain':1}):
        import compiled_graph,metadata_context
        selected_meta=frames[oid];parent=s.val(selected_meta[3])
        selected_kind=metadata_identifiers.class_labels().get(s.val(selected_meta[2]),'')
        declared=[]
        if parent in frames:
            parent_kind=metadata_identifiers.class_labels().get(s.val(frames[parent][2]),'')
            parent_plan=object_view_context.plan(image[parent],parent,parent_kind,platform)
            declared=[(key,row['class_id']) for row in parent_plan['collections'] for key in row['ids']]
        if (selected_kind.endswith('Form') and parent in frames
                and (oid,s.val(selected_meta[2])) in declared):
            compiled_graph.common_identity(s.Parser(image[oid].decode('utf-8-sig')).documents(),oid,s.val(selected_meta[9]))
            affected=coverage.get('affected_assets',[])
            owner_verified=(len(affected)==1 and affected[0].get('source_row_id')==oid+'.0')
    if not declaration_only and scoped_assets is None and not template_discovery_complete and ((not owner_verified and (coverage.get('status') != 'complete' or coverage.get('candidate_set_complete') is not True))
            or not isinstance(coverage.get('expected'), int) or coverage.get('expected') != coverage.get('emitted')
            or any(coverage.get(key, 0) for key in ('opaque', 'missing', 'opaque_property_count'))):
        raise ExportUnavailable('Compiler reports incomplete selected source assets')
    help_proofs=set();roundtrip_proofs=set()
    if scoped_assets is not None:
        affected=[row for row in coverage.get('affected_assets',[]) if row.get('source_row_id') in scoped_assets
            and not (owner_verified and row.get('code')=='source_asset.form_owner_resolution.uncertain')]
        # Some scoped reports mark a Help row as a discovery miss even
        # after emitting it. Accept it only if the independent native reader
        # below proves every index entry and exact page/attachment byte.
        help_rows=[row for row in affected if row.get('code') in ('source_asset.discovery.form_help_decoder_failed','source_asset.discovery.help_decoder_failed')
            and row.get('classification')=='source_asset_candidate_missing'
            and row.get('source_row_id','').partition('.')[0]==oid
            and native_streams.routes(kind).get('.'+row['source_row_id'].partition('.')[2],{}).get('codec')=='Help']
        help_proofs={row['source_row_id'] for row in help_rows}
        affected=[row for row in affected if row not in help_rows]
        if diagnostic_verifier is not None:
            reversible={'source_asset.discovery.predefined_data_decoder_failed':'Predefined',
                'source_asset.discovery.role_rights_decoder_failed':'Rights',
                'source_asset.discovery.command_interface_decoder_failed':'CommandInterface'}
            roundtrip_proofs={row['source_row_id'] for row in affected
                if row.get('code') in reversible
                and row.get('classification')=='source_asset_candidate_missing'
                and row.get('source_row_id','').partition('.')[0]==oid
                and native_streams.routes(kind).get('.'+row['source_row_id'].partition('.')[2],{}).get('codec')==reversible[row['code']]}
            affected=[row for row in affected if row.get('source_row_id') not in roundtrip_proofs]
        if affected or coverage.get('opaque_property_count',0):
            raise ExportUnavailable('Compiler reports unsupported properties in requested native assets')

    inventory_children=set()
    def verified_fragment(*,project_root=False):
        declarations={key:(metadata_path(frames,key),metadata_name(frames,key).split('.')[-2],s.val(frames[key][9]))
                      for key in (template_misses|inventory_children)-{oid}}
        files=cf_fragment(scoped_assets or (),project_root=project_root,exact_streams=help_proofs,
                          inverse_streams=roundtrip_proofs,declarations=declarations)
        if roundtrip_proofs:diagnostic_verifier(files,roundtrip_proofs)
        return files

    inventory=tables[0].get('metadata_root_inventory', {})
    if declaration_only or scoped_assets is not None:
        root_complete=(inventory.get('expected')==1 and inventory.get('emitted')==1)
        entries=inventory.get('entries',[])
        # Root discovery can count an owned form as another root family.
        # Admit it only through actual native ownership and the complete
        # UUID/name/class/path declaration checked after objects export.
        if (type(inventory.get('expected')) is int and inventory['expected']>1 and inventory['expected']==inventory.get('emitted')==len(entries)
                and len({row.get('uuid') for row in entries})==len(entries)
                and sum(row.get('uuid')==converter_oid for row in entries)==1):
            for row in entries:
                key=row.get('uuid')
                if key==converter_oid:continue
                child=key;visited=set()
                while child!=converter_oid:
                    if child in visited or child not in frames:raise ExportUnavailable('Compiler inventory is outside selected ownership')
                    visited.add(child);child=stored_parent(image,frames,child,platform)
                if row.get('emitted_path','').replace('\\','/')!=metadata_path(frames,key):
                    raise ExportUnavailable('Compiler inventory path differs from stored ownership')
                inventory_children.add(key)
            root_complete=bool(inventory_children)
        # The root inventory intentionally excludes stored owned Form/Template
        # definitions. Their scoped metadata count and the UUID-bearing XML
        # returned below must prove the declaration instead.
        owned_complete=(converter_selected.count('.')>=3 and inventory.get('expected')==0
            and inventory.get('emitted')==0 and tables[0].get('metadata_xml_rows')==1)
        if (inventory.get('candidate_set_complete') is not True and not template_discovery_complete) or inventory.get('missing')!=0 or not (root_complete or owned_complete):
            diagnostic=next((row.get('diagnostic') or {} for row in inventory.get('entries',[])
                if row.get('uuid')==converter_oid and not row.get('emitted_path')), {})
            code=diagnostic.get('code')
            if (kind=='Configuration' and code=='metadata_source.unknown.malformed.legacy_option_none'
                    and inventory.get('candidate_set_complete') is True
                    and inventory.get('expected')==inventory.get('missing')==1 and inventory.get('emitted')==0):
                try:
                    return verified_fragment(project_root=True)
                except ValueError as error:
                    raise ExportUnavailable('Compiler cannot render the scoped configuration fragment: '+str(error)) from error
            raise ExportUnavailable('Compiler cannot render the complete scoped metadata declaration'+(': '+str(code) if code else ''))
    for row in inventory.get('entries', []):
        if row.get('uuid') == converter_oid and not row.get('emitted_path'):
            diagnostic = row.get('diagnostic') or {}
            raise ExportUnavailable('Compiler cannot render selected XML: '+diagnostic.get('code', 'unknown'))
    try:
        result = subprocess.run([str(executable), 'objects', 'export', '--rows-dir', str(source),
                                 '--target-dir', str(target), '--object', converter_selected, '--platform', compiler_platform],
                                capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ExportUnavailable('ibcmd selected-object export timed out') from None
    if result.returncode:
        if ((declaration_only or scoped_assets is not None)
                and b'selected source asset conversion is incomplete:' in result.stderr):
            try:
                return verified_fragment()
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the scoped resource fragment: '+str(error)) from error
        message = (result.stderr or result.stdout).decode('utf-8', errors='replace')[:2000]
        raise ExportUnavailable('ibcmd selected-object export rejected: '+message)
    try: report = json.loads(result.stdout.decode('utf-8-sig'))
    except (ValueError, UnicodeError): raise ExportUnavailable('Invalid ibcmd object export report') from None
    objects = report.get('objects', [])
    if len(objects) != 1 or objects[0].get('object') != converter_selected:
        raise ExportUnavailable('ibcmd did not export the selected object')
    files = {}; total = 0; found = False;proven_declarations=set();required_declarations=template_misses|inventory_children
    for name in objects[0].get('written', []):
        path = target/name
        if Path(name).is_absolute() or '..' in Path(name).parts or target.resolve() not in path.resolve().parents or path.is_symlink():
            raise ValueError('Unsafe compiler output path')
        if not path.is_file() or path.stat().st_size > s.MAX_BYTES:
            raise ExportUnavailable('Missing or oversized compiler file')
        raw = path.read_bytes(); total += len(raw)
        if total > s.MAX_STORAGE_BYTES: raise ValueError('Oversized selected export')
        if not declaration_only:files[name.replace('\\', '/')] = raw
        if path.suffix.lower() == '.xml':
            if b'<!DOCTYPE' in raw.upper(): raise ValueError('DOCTYPE is unsupported')
            node = E.fromstring(raw)
            for child in node if node.tag=='{http://v8.1c.ru/8.3/MDClasses}MetaDataObject' else ():
                key=child.get('uuid')
                if key in required_declarations:
                    if name.replace('\\','/')!=metadata_path(frames,key):
                        raise ExportUnavailable('Stored compiler declaration differs from native path')
                    try:declaration_node(node,key,metadata_name(frames,key).split('.')[-2],s.val(frames[key][9]))
                    except ValueError as error:raise ExportUnavailable(str(error)) from None
                    if key in proven_declarations:raise ExportUnavailable('Duplicate stored compiler declaration')
                    proven_declarations.add(key)
            if node.tag.endswith('}MetaDataObject') and any(child.get('uuid') == oid for child in node):
                try: files[name.replace('\\', '/')] = object_view_context.bind_children(raw, oid, context_plan['collections'], descriptions)
                except ValueError as error: raise ExportUnavailable(str(error)) from None
                found = True
    if required_declarations-proven_declarations:raise ExportUnavailable('Compiler omitted a proven owned template declaration or stored child')
    if not found: raise ExportUnavailable('Selected UUID missing from compiler XML')
    if parent is not None and not declaration_only:
        definition=next(name for name,raw in files.items() if name.endswith('.xml') and E.fromstring(raw).tag.endswith('}MetaDataObject')
            and any(child.get('uuid')==oid for child in E.fromstring(raw)))
        files={name:raw for name,raw in files.items() if name==definition or name.startswith(definition[:-4]+'/')}
    if (owner_verified and not declaration_only) or scoped_assets is not None:
        import export_coverage
        definition=next(name for name,raw in files.items() if name.endswith('.xml') and E.fromstring(raw).tag.endswith('}MetaDataObject')
                        and any(child.get('uuid')==oid for child in E.fromstring(raw)))
        node=next(child for child in E.fromstring(files[definition]) if child.get('uuid')==oid)
        selected_kind=node.tag.rsplit('}',1)[-1]
        owned={key:raw for key,raw in image.items() if key==oid or (key in scoped_assets if scoped_assets is not None else key.startswith(oid+'.'))}
        # objects export can omit a module owned by a real inline/root feature.
        # Its text is independently readable from the source container. This
        # supplies only the known whole BSL file; it never writes native bytes.
        record=dict(id=oid,kind=selected_kind,path=definition,node=node)
        assets=native_streams.asset_owners({oid:record})
        for key,raw in owned.items():
            identity,separator,suffix=key.partition('.');asset=assets.get(identity)
            if not separator or identity==oid or asset is None:continue
            route=native_streams.routes(asset['kind']).get('.'+suffix)
            if route is None or route['codec']!='Module':continue
            text=export_coverage._module(raw)
            if text is None:continue
            name=native_streams.export_path(asset,route);whole=text.encode('utf-8')
            if name in files:
                if not xml_compare.file_equal(name,files[name],whole):raise ExportUnavailable('Compiler changed source feature module: '+name)
            else:
                total+=len(whole)
                if len(whole)>s.MAX_BYTES or total>s.MAX_STORAGE_BYTES:raise ExportUnavailable('Oversized source feature module')
                files[name]=whole
        bindings=export_coverage.require_complete_export(owned,{oid:dict(id=oid,kind=selected_kind,path=definition,node=node)},files,exact_streams=help_proofs)
        if scoped_assets is not None:files={name:raw for name,raw in files.items() if name==definition or name in bindings}
    if roundtrip_proofs:diagnostic_verifier(files,roundtrip_proofs)
    return files


def owned_files(files,oid):
    """A stored child's emitted declaration is context, not an owner's file."""
    import partial_structure
    declarations=[]
    for name,raw in files.items():
        if not name.endswith('.xml'):continue
        node=E.fromstring(raw)
        if node.tag==partial_structure.export.Q+'MetaDataObject' and len(node)==1 and node[0].get('uuid')==oid:
            declarations.append((name,node[0]))
    if len(declarations)!=1:raise ValueError('Selected file ownership requires one metadata declaration')
    name,node=declarations[0]
    children={path for path,_ in partial_structure.child_paths(node,name).values()}
    return {path:raw for path,raw in files.items() if not any(path==child or path.startswith(child[:-4]+'/') for child in children)}


def properties(raw):
    if raw is None: return {}
    if b'<!DOCTYPE' in raw.upper(): raise ValueError('DOCTYPE is unsupported')
    result = {}; seen = set()
    def visit(node, path):
        if path in seen: raise ValueError('Ambiguous XML child identity')
        seen.add(path)
        for key, value in sorted(node.attrib.items()): result[path+'/@'+key] = value
        if not len(node): result[path] = node.text or ''
        counts = {}
        for child in node:
            tag = child.tag.rsplit('}', 1)[-1]; counts[tag] = counts.get(tag, 0)+1
            identity = next((key+'='+child.get(key) for key in ('uuid', 'id', 'name') if child.get(key) is not None), str(counts[tag]))
            visit(child, path+'/'+tag+'['+identity+']')
    root = E.fromstring(raw); visit(root, root.tag.rsplit('}', 1)[-1])
    return result


def compare(request):
    executable = Path(request['executable']).resolve()
    if not executable.is_file(): raise ValueError('Missing ibcmd executable')
    oid = str(uuid.UUID(request['object_id']))
    if request.get('before') is None and request.get('after') is None:
        raise ValueError('At least one snapshot side is required')
    cache = history_xml_cache.Cache.configured(executable, request['platform'], oid)
    sides = {}
    with tempfile.TemporaryDirectory(prefix='crs-object-view-') as directory:
        for side in ('before', 'after'):
            if request.get(side) is None: sides[side] = {}; continue
            source = request[side]
            def produce():
                return export(executable, request['platform'], source, oid, Path(directory)/side)
            try:
                sides[side] = cache.use(source, produce) if cache is not None else produce()
            except ExportUnavailable as error:
                return dict(status='unavailable', side=side, reason=str(error), representation='xml')
    files = []
    for name in sorted(set(sides['before']) | set(sides['after'])):
        before, after = sides['before'].get(name), sides['after'].get(name)
        if before == after: continue
        a, b = object_changes.value(before), object_changes.value(after)
        row = dict(path=name, before=a, after=b, action='create' if before is None else 'delete' if after is None else 'modify')
        if all(v['format'] == 'text' for v in (a, b) if v is not None):
            if sum(len(v) for v in (before, after) if v is not None) <= object_changes.MAX_DIFF_TEXT:
                row['diff'] = object_changes.text_diff(a['text'] if a else '', b['text'] if b else '', name)
            else: row['diff_omitted'] = 'text_size_limit'
        if name.lower().endswith('.xml'):
            left, right = properties(before), properties(after)
            row['properties'] = [dict(path=key, before=left.get(key), after=right.get(key))
                                 for key in sorted(set(left) | set(right)) if left.get(key) != right.get(key)]
        files.append(row)
    return dict(status='available', representation='xml', files=files)


def read_context(request):
    oid=str(uuid.UUID(request['object_id']))
    storage=s.decode_storage(request['snapshot'])
    (_,docs,compressed,streams),=external_data.iter_native(storage,{oid},partial_externals=True)
    metadata=docs[0];body=s.inflate(compressed);platform=request['platform']
    kind=metadata_identifiers.class_labels()[s.val(metadata[2])]
    result=object_view_context.plan(body,oid,kind,platform)
    resource_refs=set()
    if kind=='Configuration' and streams:
        try:
            owners={identity:dict(kind=kind,object_id=oid) for identity in native_streams.identities(metadata)}
            roles=native_streams.roles(kind,oid,streams,owners)
        except (ValueError,IndexError,UnicodeError):
            roles={}
        for name,role in roles.items():
            if role not in native_streams.STRUCTURED_ROLES:continue
            try:
                if role=='standalone-content' and root_standalone(body,metadata,platform)!=name:continue
                resource_refs.update(external_dependencies.stream_references(
                    kind,oid,body,{name:s.inflate(streams[name])},owners,partial=True))
            except (ValueError,IndexError,UnicodeError):
                # Keep the native result available. XML export checks every selected record.
                continue
    result['references']=sorted((set(result['references'])|resource_refs)-{oid,s.ZERO})
    result['dependencies']=sorted((set(s.metadata_relations(metadata[14]))|resource_refs)-{oid,s.ZERO})
    context=request.get('context')
    if 'context_file' in request:
        if context is not None:raise ValueError('Multiple sources for addressed graph')
        context=metadata_context.read_context_file(request['context_file'],request.get('context_artifact'))
    if context is not None:
        result.update(addressed_context(context,oid,metadata,result,request.get('context_names') or ()))
    return result


def addressed_context(context, oid, metadata, plan, context_names):
    """Resolve names via one graph and select only the bodies required by ibcmd."""
    rows={}
    for key,docs in metadata_context.iter_context_objects(context):
        row=docs[0]
        if key==oid:serialization_context.validate_metadata(metadata,row,oid)
        rows[key]=dict(id=key,class_id=s.val(row[2]),parent_id=s.val(row[3]),name=s.val(row[9]))
    if oid not in rows:raise ValueError('Selected object is absent from addressed context')
    registered=set()
    for collection in plan['collections']:
        for child in collection['ids']:
            row=rows.get(child,{})
            if (row.get('class_id'),row.get('parent_id'))!=(collection['class_id'],oid):
                raise ValueError('Stored child differs from addressed context')
            registered.add(child)
    names=set(context_names)
    parents={rows[oid]['parent_id']}-{s.ZERO}
    if not parents<=rows.keys():raise ValueError('Selected parent is absent from addressed context')
    candidates=(registered|set(plan['dependencies'])|set(plan['references'])|parents)&rows.keys()
    pending=list((set(plan['references'])|parents)&rows.keys())
    pending.extend(key for key in candidates if rows[key]['name'] in names)
    bodies=set()
    while pending:
        key=pending.pop()
        if key==oid or key in bodies:continue
        bodies.add(key)
        parent=rows[key]['parent_id']
        if parent==s.ZERO:continue
        if parent not in rows:raise ValueError('Dependency parent is absent from addressed context')
        pending.append(parent)
    return dict(descriptions=[rows[key] for key in sorted(candidates|bodies|{oid})],body_ids=sorted(bodies))


def dispatch(request):
    return read_context(request) if request.get('mode')=='context' else compare(request)


if __name__ == '__main__':
    from serializer_cli import run
    run(dispatch)
