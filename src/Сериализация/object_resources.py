"""Whole-file resource ownership for addressed compilation, never a writer."""
from pathlib import Path,PurePosixPath
import uuid,base64
import native_streams
import partial_baseline as partial
import xml_compare


def source_map(context,key):
    context.declaration(key);definition=context.data['objects'][key]['definition']
    node=partial.metadata(context.frozen/definition['path'],key)
    assets=native_streams.asset_owners({key:dict(id=key,**definition,node=node)});result={}
    for name in context.rows[key]['externals']:
        owner,suffix=name.split('.',1);asset=assets.get(owner)
        if asset is None:continue
        rule=native_streams.routes(asset['kind']).get('.'+suffix)
        if rule is None:continue
        path=native_streams.export_path(asset,rule);result[path]=name
        if rule['codec']=='ManagedForm':result[str(PurePosixPath(path).with_suffix('')/'Module.bsl')]=name
    return result,assets


def read_source(context,key,keys):
    import external_dependencies,object_xml_changes,native_metadata as native
    context.read(set(keys)|{key});_,assets=source_map(context,key)
    definition=context.data['objects'][key]['definition']
    if definition['kind'] in ('Form','CommonForm') and key+'.0' in context.rows[key]['externals']:
        context.read({key+'.0'})
    style_owners=native_streams.named_style_owners(context.data['objects'],context.root)
    found=external_dependencies.stream_references(definition['kind'],key,context.image[key],{name:context.image[name] for name in keys},{**style_owners,**assets},partial=True)
    features={native.val(value):owner for owner,docs in context.objects.items() for value in docs[0][13][1:]}
    for value in found:
        owner=value if value in context.objects else features.get(value)
        if owner is not None:
            context.prerequisites(owner);context.source_dependencies.setdefault(key,set()).add(owner)
    unresolved=found-context.objects.keys()-features.keys()
    if unresolved:
        # Resource TypeIds name generated identities rather than metadata UUIDs.
        # The coherent descriptor identifies their possible owners. Read only
        # these linked declarations and prove the exact native generated IDs.
        import compiled_graph
        records={}
        for owner in native.metadata_relations(context.objects[key][0][14]):
            if owner not in context.objects or owner in (key,context.root):continue
            context.declaration(owner);row=context.data['objects'][owner];definition=row['definition']
            records[owner]=dict(id=owner,**definition,parent_id=row['parent_id'],node=partial.metadata(context.frozen/definition['path'],owner))
        index=compiled_graph.TypeIndex(records,context.image,context.request['platform'],context=context.objects)
        context.source_dependencies.setdefault(key,set()).update(owner for value in unresolved if (owner:=index.owner_for_generated(value)) is not None)
    files=object_xml_changes.export(Path(context.request['executable']),context.request['platform'],context.sources(),key,
        context.folder/('asset-'+uuid.uuid4().hex),selected_assets=keys,verify_form_owner=True,
        diagnostic_verifier=lambda files,names:verify_source(context,key,files,names))
    context.store_assets(key,files,keys)


def routes(records,*,codecs=None):
    result={}
    owners=native_streams.asset_owners(records)
    configuration_features={row['object_id'] for identity,row in owners.items() if row['kind']=='Configuration' and identity!=row['object_id']}
    for identity,record in owners.items():
        if record['kind']=='Configuration' and identity==record['object_id'] and identity in configuration_features:continue
        for suffix,rule in native_streams.routes(record['kind']).items():
            if codecs is not None and rule['codec'] not in codecs:continue
            try:path=native_streams.export_path(record,rule)
            except ValueError:
                if rule['codec']=='Template':continue
                raise
            result[identity+suffix]=dict(owner_id=record['object_id'],path=path,codec=rule['codec'],kind=record['kind'])
            if rule['codec']=='Template':result[identity+suffix]['template_type']=record['node'].findtext(partial.export.Q+'Properties/'+partial.export.Q+'TemplateType')
    return result


def matches(route,path):
    primary=route['path'];codec=route['codec']
    if path==primary:return True
    if codec=='Module':return path==str(PurePosixPath(primary).with_suffix('.bin'))
    if codec in ('Help','Picture','ManagedForm','Flowchart') or codec=='Template' and primary.endswith('.xml'):
        return path.startswith(str(PurePosixPath(primary).with_suffix(''))+'/')
    return False


def plan(context,definitions,snapshot):
    """Candidate paths select reads; native export proves actual file bindings."""
    records={}
    for key in definitions:
        context.declaration(key);definition=context.data['objects'][key]['definition']
        records[key]=dict(id=key,**definition,node=partial.metadata(context.frozen/definition['path'],key))
    return plan_records(records,definitions,snapshot,entries=context.data['entries'])


def plan_records(records,definitions,snapshot,*,entries=None):
    """The same path/stream contract for addressed snapshots or a frozen CF."""
    prior=routes(records);future=routes(definitions)
    # Also recognize existing source paths while the whole metadata selects a
    # different resource representation. A final full export must justify it.
    bindings={};requested=set()
    for name in snapshot:
        target={key for key,row in future.items() if matches(row,name)}
        source={key for key,row in prior.items() if matches(row,name)};found=target|source
        if found:
            selected=target or source;active=future if target else prior
            owners={active[key]['owner_id'] for key in selected}
            if len(owners)!=1:raise ValueError('Addressed file has ambiguous native resource ownership: '+name)
            bindings[name]=dict(owner_id=owners.pop(),streams=sorted(selected),target_streams=sorted(target));requested.update(found)
    whole={key for key in requested if key in future and future[key]['path'] in snapshot}
    result=dict(routes=future,prior_routes=prior,requested=requested,whole=whole,files=bindings)
    if entries is not None:
        result['retired']=retired_streams(records,definitions,entries)
        result['replacements']=representation_changes(records,definitions,result,entries)
    return result


def retired_streams(records,definitions,entries):
    """A removed inline identity retires all its real source stream keys."""
    before=native_streams.asset_owners(records);after=native_streams.asset_owners(definitions)
    retired=before.keys()-after.keys();prior=routes(records);result={}
    for identity in retired:
        if before[identity]['kind']=='Configuration':raise ValueError('Cannot remove the configuration stream feature identity')
    for key,entry in entries.items():
        identity,separator,_=key.partition('.')
        if not separator or identity not in retired:continue
        owner=before[identity]
        if entry['owner_id']!=owner['object_id']:raise ValueError('Retired feature stream has another native owner: '+key)
        route=prior.get(key,dict(owner_id=owner['object_id'],path=None,codec='Opaque',kind=owner['kind']))
        result[key]=dict(route,reason='retired-feature')
    return result


def retired_files(data,resources):
    """Old files survive only when a target resource claims the same path."""
    claimed={name for name,row in resources['files'].items() if row.get('target_streams',set(row['streams']) & resources['routes'].keys())}
    return {name for key in resources.get('retired',{}) for name in data['entries'][key]['outputs']}-claimed


def representation_changes(records,definitions,resources,entries):
    """A whole template declaration selects its representation, not its suffix."""
    before=native_streams.asset_owners(records);after=native_streams.asset_owners(definitions);result={}
    field=partial.export.Q+'Properties/'+partial.export.Q+'TemplateType'
    for key in resources['whole'] & entries.keys():
        route=resources['routes'][key];identity=key.partition('.')[0]
        if route['codec']!='Template' or identity not in before or identity not in after:continue
        if before[identity]['node'].findtext(field)!=after[identity]['node'].findtext(field):result[key]=route
    return result


def replaced_representation_files(data,resources,replacements,frozen,working,snapshot):
    """Only files unclaimed by the target representation become obsolete."""
    from partial_compilation import frozen_file
    claimed={name for name,row in resources['files'].items() if row.get('target_streams')}
    obsolete=set()
    for key,route in replacements.items():
        before=resources['prior_routes'][key]
        for name in data['entries'][key]['outputs']:
            raw=frozen_file(frozen,name,data['files'][name]).read_bytes()
            relative=PurePosixPath(name).relative_to(PurePosixPath(before['path']).parent)
            projected=str(PurePosixPath(route['path']).parent/relative)
            for candidate in {name,projected}-claimed:
                obsolete.add(candidate)
                if candidate in snapshot:
                    actual=frozen_file(working,candidate,snapshot[candidate]).read_bytes()
                    if not xml_compare.file_equal(candidate,raw,actual):raise ValueError('Obsolete resource representation has competing local edits: '+candidate)
    return obsolete


def relocated_files(data,resources):
    """Map actual files through stable stream identities and unchanged codecs."""
    result={};owners={}
    for name,row in data['files'].items():
        for oid in row['owner_ids']:owners.setdefault(oid,[]).append(name)
    for key,before in resources.get('prior_routes',{}).items():
        after=resources['routes'].get(key)
        if after is None or before['path']==after['path']:continue
        if before['owner_id']!=after['owner_id']:raise ValueError('Existing native stream UUID cannot move to another metadata owner: '+key)
        if (before['codec'],before['kind'],PurePosixPath(before['path']).suffix)!=(after['codec'],after['kind'],PurePosixPath(after['path']).suffix):continue
        prefix=str(PurePosixPath(before['path']).with_suffix(''))+'/'
        future_prefix=str(PurePosixPath(after['path']).with_suffix(''))+'/'
        for name in owners.get(before['owner_id'],()):
            if not matches(before,name):continue
            if name==before['path']:target=after['path']
            elif before['codec']=='Module':target=str(PurePosixPath(after['path']).with_suffix('.bin'))
            elif name.startswith(prefix):target=future_prefix+name[len(prefix):]
            else:raise ValueError('Unmapped relocated resource file: '+name)
            partial.relative(target)
            if name in result and result[name]!=target:raise ValueError('Conflicting relocated resource file: '+name)
            result[name]=target
    return result


def verify_retired_files(data,resources,frozen,working,snapshot):
    from partial_compilation import frozen_file
    names=retired_files(data,resources)
    for name in names & snapshot.keys():
        before=frozen_file(frozen,name,data['files'][name]).read_bytes();after=frozen_file(working,name,snapshot[name]).read_bytes()
        if not xml_compare.file_equal(name,before,after):raise ValueError('Retired feature has competing local file edits: '+name)
    return names


def replaced_files(context,resources,definitions):
    """Only an explicitly supplied whole primary file authorizes omissions."""
    result=set();moves=relocated_files(context.data,resources)
    for key in resources['whole']:
        entry=context.data['entries'].get(key)
        if entry is None:continue
        owner=entry['owner_id'];old=context.data['objects'][owner]['definition']['path'];new=definitions[owner]['path']
        for name in entry['outputs']:
            if name in moves:result.add(moves[name])
            elif old!='Configuration.xml' and name.startswith(old[:-4]+'/'):result.add(new[:-4]+name[len(old)-4:])
            else:result.add(name)
    return result


def changed(context,resources,structure):
    """Text/bundle changes; retired native links are handled by retargeted."""
    previous={new:old for old,new in structure['plan'].get('renamed_paths',{}).items()}
    result={key for key in resources['whole'] if key not in context.data['entries']};submitted=structure['files']
    for path,row in resources['files'].items():
        if path not in submitted:continue
        source=previous.get(path,path);raw=(context.frozen/source).read_bytes() if source in context.data['files'] else None
        if not xml_compare.file_equal(path,raw,submitted[path]):result.update(row['streams'])
    relocated=structure['plan'].get('renamed_paths',{})
    for key in resources['whole']:
        if any(relocated.get(path,path) not in submitted for path in context.data['entries'].get(key,{}).get('outputs',())):result.add(key)
    return result


def retired_identities(records,targets,removed=()):
    """Retired stored, inline and generated identities from whole declarations."""
    import compiled_graph,compiled_dependencies
    retired=set(removed)
    for oid,record in records.items():
        features=set(compiled_graph.features(record))
        if oid in retired:missing=features
        elif oid in targets:missing=features-set(compiled_graph.features(targets[oid]))
        else:missing=set()
        retired.update(missing)
        for owner,generated in compiled_dependencies.generated_owners(record).items():
            if owner in retired:retired.update(generated)
    return retired


def retargeted_metadata(records,targets,whole,read_source,removed=(),*,retired=None):
    """Recompile whole supplied metadata whose native UUID resolution changes."""
    import compiled_graph,native_metadata as native
    if retired is None:retired=retired_identities(records,targets,removed)
    owners=(set(whole)&records.keys()&targets.keys())-set(removed)
    if not retired or not owners:return {}
    image=read_source(owners);result={}
    for owner in owners:
        found=compiled_graph.atoms(native.Parser(image[owner].decode('utf-8-sig')).documents())&retired
        if found:result[owner]=sorted(found)
    return result


def retargeted(records,targets,entries,whole,read_source,removed=(),*,retired=None):
    """Whole submitted resources must rebind references to retired identities.

    An unchanged readable name can now denote a replacement UUID. Only stock
    compiler output may update that link; unsubmitted resources stay untouched.
    """
    import external_dependencies
    if retired is None:retired=retired_identities(records,targets,removed)
    if not retired:return {}
    assets=native_streams.asset_owners(records);keys={}
    for key in whole:
        if key not in entries:continue
        owner=entries[key]['owner_id'];record=records.get(owner)
        if record is None:continue
        role=native_streams.roles(record['kind'],owner,[key],assets)[key]
        if role in native_streams.STRUCTURED_ROLES:keys[key]=owner
    if not keys:return {}
    image=read_source(set(keys)|set(keys.values()));result={}
    for key,owner in keys.items():
        found=external_dependencies.stream_references(records[owner]['kind'],owner,image[owner],{key:image[key]},assets,partial=True)&retired
        if found:result[key]=sorted(found)
    return result


def empty_file(route,raw):
    """Recognize explicit empty representations, without changing their bytes."""
    codec=route['codec']
    if codec=='CommandInterface':
        value=xml_compare.file_document(route['path'],raw)
        return (value[0]=='{http://v8.1c.ru/8.3/xcf/extrnprops}CommandInterface'
            and set(value[1])=={'version'} and value[1]['version'] in ('2.20','2.21') and not value[2] and not value[3])
    if codec=='Module' or codec=='Template' and route['path'].endswith('.txt'):
        return raw in (b'',b'\xef\xbb\xbf')
    if codec=='Template' and route['path'].endswith('.bin'):return raw==b''
    namespace={'Help':'http://v8.1c.ru/8.3/xcf/extrnprops','Predefined':'http://v8.1c.ru/8.3/xcf/predef',
        'AdditionalIndexes':'http://v8.1c.ru/8.3/xcf/extrnprops','Aggregates':'http://v8.1c.ru/8.3/xcf/extrnprops'}.get(codec)
    if namespace is None:return False
    import xml_namespaces,xml_qnames
    root,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    allowed={'version'}
    if codec=='Predefined' and root.get(xml_qnames.XSI+'type') is not None:
        if xml_qnames.qname(root.get(xml_qnames.XSI+'type'),xml_namespaces.context(scopes,root))!=(namespace,native_streams.predefined_xml_type(route['kind'])):return False
        allowed.add(xml_qnames.XSI+'type')
    expected={'Help':'Help','Predefined':'PredefinedData','AdditionalIndexes':'AdditionalIndexes',
        'Aggregates':'AccumulationRegisterAggregates'}[codec]
    return (root.tag=='{'+namespace+'}'+expected and not len(root) and not (root.text or '').strip()
        and set(root.attrib)<=allowed and root.get('version') in ('2.20','2.21'))


def source_equal(context,resources,path,raw):
    if path in context.data['files'] and xml_compare.file_equal(path,(context.frozen/path).read_bytes(),raw):return True
    row=resources['files'].get(path)
    if row is None:return False
    import export_coverage
    keys=row['streams']
    if keys and all(key in resources['routes']
            and key not in context.rows[row['owner_id']]['externals'] and path==resources['routes'][key]['path']
            and empty_file(resources['routes'][key],raw) for key in keys):return True
    return all(key in resources['routes'] and resources['routes'][key]['codec']=='Module' and empty_file(resources['routes'][key],raw)
        and (key not in context.rows[row['owner_id']]['externals'] or export_coverage._module(context.image[key])=='') for key in keys)


def clear_intents(resources,files):
    """Empty whole resources may mean removal, never a fabricated native blob."""
    return {key for key,row in resources['routes'].items() if clears_as_removal(row) and row['path'] in files
        and empty_file(row,files[row['path']])}


def clears_as_removal(route):
    return route['codec']=='Help' or route['codec']=='Template' and route['path'].endswith('.bin')


def complete_clears(records,files):
    """Bind whole resources that the complete compiler input should omit."""
    codecs=set()
    if any(name.endswith('/Help.xml') for name in files):codecs.add('Help')
    if any(name.endswith('/Template.bin') and raw==b'' for name,raw in files.items()):codecs.add('Template')
    if not codecs:return {}
    known=routes(records,codecs=codecs)
    result={}
    for key in clear_intents(dict(routes=known),files):
        path=known[key]['path']
        if path in result:raise ValueError('Ambiguous cleared native stream: '+path)
        result[path]=key
    prefixes={str(PurePosixPath(path).with_suffix('')) for path in result if path.endswith('/Help.xml')}
    if prefixes:
        for name in files:
            if any(str(parent) in prefixes for parent in PurePosixPath(name).parents):
                raise ValueError('Page or attachment remains for cleared help: '+name)
    return result


def restore_removed_resources(cleared,expected,rendered,image):
    """Restore a submitted representation only after proving native removal."""
    for path,key in cleared.items():
        if key in image or path in rendered and not xml_compare.file_equal(path,expected[path],rendered[path]):
            raise ValueError('Native resource remains for cleared file: '+path)
    return {path:expected[path] for path in cleared}


def restore_complete_empty_resources(records,expected,rendered,image,*,cleared=None):
    """Prove explicit empty files omitted by the full compiler export."""
    if cleared is None:cleared=complete_clears(records,expected)
    result=restore_removed_resources(cleared,expected,rendered,image)
    supported={'Predefined.xml':'Predefined','Aggregates.xml':'Aggregates',
               'CommandInterface.xml':'CommandInterface','MainSectionCommandInterface.xml':'CommandInterface'}
    missing={name:supported[leaf] for name in expected.keys()-rendered.keys()
             if (leaf:=name.rsplit('/',1)[-1]) in supported}
    if not missing:return result
    known=routes(records,codecs=set(missing.values()));bindings={}
    for key,route in known.items():
        path=route['path']
        if missing.get(path)!=route['codec']:continue
        if path in bindings:raise ValueError('Ambiguous empty native resource: '+path)
        bindings[path]=dict(owner_id=route['owner_id'],streams=[key])
    restored,_=normalize_empty_exports(dict(routes=known,files=bindings),
        {name:expected[name] for name in bindings},{},image,records)
    result.update(restored)
    return result


def compilation_files(data,frozen,resources,files,clearing):
    """Deleted payloads are not submitted; real old data may be compiler context."""
    result=dict(files)
    for key in clearing:
        route=resources['routes'][key];path=route['path']
        if route['codec']=='Help':result.pop(path,None);continue
        # Binary template metadata requires a payload in ibcmd bootstrap. Use
        # an existing exported resource solely as context, then discard that
        # native payload. No synthetic bytes or application writer are used.
        previous=data['entries'].get(key,{}).get('outputs',())
        from partial_compilation import frozen_file
        values=[frozen_file(frozen,name,data['files'][name]).read_bytes() for name in previous]
        previous_value=next((raw for raw in values if raw),None)
        if previous_value is None:
            from ibcmd_backend import CompilationRejected
            raise CompilationRejected('ibcmd requires existing nonempty context for empty binary template metadata: '+path)
        result[path]=previous_value
    return result


def normalize_empty_exports(resources,expected,rendered,image,records):
    """Comparison only: prove omitted empty resources by the actual native state."""
    import export_coverage,native_predefined_reader,native_resource_references
    admitted={}
    for path,raw in expected.items():
        if path in rendered and not xml_compare.file_equal(path,raw,rendered[path]):continue
        info=resources['files'].get(path)
        if info is None:continue
        keys=[key for key in info['streams'] if key not in resources.get('retired',{})]
        if not keys:continue
        def empty_target(key):
            route=resources['routes'].get(key)
            if route is None:return False
            if route['codec']=='ManagedForm' and path==str(PurePosixPath(route['path']).with_suffix('')/'Module.bsl'):
                return raw in (b'',b'\xef\xbb\xbf')
            return route['path']==path and empty_file(route,raw)
        if not all(empty_target(key) for key in keys):continue
        def empty(key):
            if key not in image:return True
            content=image[key];codec=resources['routes'][key]['codec']
            if codec=='Module':return export_coverage._module(content)==''
            if codec=='ManagedForm':return not export_coverage._form_module(content)
            if codec=='Template':return content==b'' or resources['routes'][key]['path'].endswith('.txt') and content==b'\xef\xbb\xbf'
            if codec=='Predefined':return not native_predefined_reader.read(content,records[info['owner_id']]['kind'])
            if codec=='AdditionalIndexes':
                indexes=set();native_resource_references.additional_indexes(content,index_ids=indexes);return not indexes
            if codec=='Aggregates':return native_resource_references.empty_aggregates(content)
            if codec=='CommandInterface':return export_coverage.empty_command_interface(content)
            if codec=='Help':
                def nonempty(_):raise ValueError('Native Help resource is nonempty: '+key)
                export_coverage._help(content,path,{},nonempty);return True
            return False
        if not all(empty(key) for key in keys):raise ValueError('Native resource is nonempty for an explicitly empty target: '+path)
        admitted[path]=raw
    return dict(rendered,**admitted),sorted(admitted)


def xml_records(files):
    from xml.etree import ElementTree as ET
    records={}
    for path,raw in files.items():
        if not path.endswith('.xml'):continue
        root=ET.fromstring(raw)
        if root.tag!=partial.export.Q+'MetaDataObject' or len(root)!=1:continue
        node=root[0];oid=node.get('uuid');records[oid]=dict(id=oid,kind=node.tag.removeprefix(partial.export.Q),path=path,node=node,xml_version=root.get('version'))
    return records


def empty_source_files(files,names,image):
    """Represent only actually empty known streams; caller proves the inverse."""
    import export_coverage,native_predefined_reader,native_resource_references
    records=xml_records(files)
    result={};planned=routes(records)
    for name in names:
        route=planned.get(name)
        if route is None or route['path'] in files:continue
        content=image[name];codec=route['codec']
        if codec=='Module' and export_coverage._module(content)=='':result[route['path']]=b'';continue
        if codec=='Template' and route['path'].endswith('.txt') and content in (b'',b'\xef\xbb\xbf'):
            result[route['path']]=content;continue
        if codec not in ('Predefined','AdditionalIndexes','Aggregates','CommandInterface','Help'):continue
        kind=native_streams.family(route['kind'])
        if codec=='Predefined':
            if native_predefined_reader.read(content,kind):continue
        elif codec=='AdditionalIndexes':
            indexes=set();native_resource_references.additional_indexes(content,index_ids=indexes)
            if indexes:continue
        elif codec=='Aggregates':
            if not native_resource_references.empty_aggregates(content):continue
        elif codec=='CommandInterface':
            if not export_coverage.empty_command_interface(content):continue
        elif codec=='Help':
            import native_metadata as native
            if native.render(export_coverage._group(content)) not in ('{5,0}','{5,0,0}'):continue
        version=records[route['owner_id']]['xml_version']
        if version not in ('2.20','2.21'):raise ValueError('Unknown source XML version for empty resource')
        tag={'Predefined':'PredefinedData','AdditionalIndexes':'AdditionalIndexes','Aggregates':'AccumulationRegisterAggregates',
            'CommandInterface':'CommandInterface','Help':'Help'}[codec]
        namespace='http://v8.1c.ru/8.3/xcf/'+('predef' if codec=='Predefined' else 'extrnprops')
        attributes=(' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="'+native_streams.predefined_xml_type(kind)+'"') if codec=='Predefined' else ''
        result[route['path']]=('<'+tag+' xmlns="'+namespace+'"'+attributes+' version="'+version+'"/>').encode('utf-8')
    return result


def source_values_equal(route,before,after):
    """Compare complete source values, including nontext module companions."""
    import native_metadata as native
    if before==after:return True
    if route['codec']=='Module':
        import export_coverage,module_commit
        return (export_coverage._module(before) is not None and export_coverage._module(before)==export_coverage._module(after)
            and module_commit.module_companions(before)==module_commit.module_companions(after))
    if route['codec']=='Template' and route['path'].endswith('.txt'):
        return before.decode('utf-8-sig')==after.decode('utf-8-sig')
    if route['codec']=='Template' and route.get('template_type')=='DataCompositionAppearanceTemplate':
        return xml_compare.file_equal(route['path'],before,after)
    if route['codec']=='Template' and route.get('template_type')=='GraphicalSchema':
        left_xml=before.decode('utf-8-sig').lstrip().startswith('<')
        right_xml=after.decode('utf-8-sig').lstrip().startswith('<')
        if left_xml or right_xml:
            return left_xml and right_xml and xml_compare.file_equal(route['path'],before,after)
    if route['codec']=='Template' and route.get('template_type')=='DataCompositionSchema':
        import schema_content
        return ([xml_compare.document(raw.decode('utf-8-sig')) for raw in schema_content.unpack(before)]
            ==[xml_compare.document(raw.decode('utf-8-sig')) for raw in schema_content.unpack(after)])
    if route['codec']=='Aggregates':
        from native_resource_references import empty_aggregates
        # With no rows, 1C omits the file even if the table retains columns
        # from a previous declaration. Prove emptiness before refilling it.
        if empty_aggregates(before) and empty_aggregates(after):return True
    def value(node):
        if isinstance(node,list):return tuple(value(child) for child in node)
        text=native.val(node)
        if not node.quoted and text.startswith('#base64:'):return ('bytes',base64.b64decode(''.join(text[8:].split()),validate=True))
        return node.quoted,text
    if route['codec']=='HomePageWorkArea':
        from native_resource_references import home_page_values
        return value(home_page_values(before))==value(home_page_values(after))
    return (tuple(value(row) for row in native.Parser(before.decode('utf-8-sig')).documents())
        ==tuple(value(row) for row in native.Parser(after.decode('utf-8-sig')).documents()))


def verify_source(context,key,files,names,*,selection=None,image=None):
    """A discovery warning needs a complete native inverse, not a waiver."""
    import ibcmd_backend,object_bootstrap,export_snapshot,native_metadata as native
    active=getattr(context,'verifying_resources',set())
    if key in active:raise ValueError('Cyclic native resource source verification')
    context.verifying_resources=active;active.add(key)
    try:
        native_image=context.image if image is None else image
        empty_files=empty_source_files(files,names,native_image);represented=dict(files,**empty_files)
        selected=selection if selection is not None else object_bootstrap.Selection(context,{key},represented)
        selected.closure()
        source=selected.files();source.update(empty_files)
        work=context.folder/('resource-proof-'+uuid.uuid4().hex);directory=work/'xml'
        export_snapshot.write_files(directory,source,exclusive=True);candidate=work/'proof.cf'
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=context.request['executable']),
                compiler_timeout_seconds=context.request.get('compiler_timeout_seconds')),base_free=True) as compiler:
            compiler.execute('cf','bootstrap',directory,candidate,'--platform',context.request['platform'],'--base-free')
        inventory,_=ibcmd_backend.record_fingerprints(candidate);rebuilt=ibcmd_backend.read_records(candidate,set(names)&inventory.keys())
        planned=routes(xml_records(files))
        for name in names:
            route=planned[name]
            if name not in rebuilt:
                if route['codec']=='Help' and route['path'] in empty_files:continue
                raise ValueError('Compiler source export loses native resource values: '+name)
            if not source_values_equal(route,native_image[name],rebuilt[name]):raise ValueError('Compiler source export loses native resource values: '+name)
        files.update(empty_files)
        return dict(compiled_cf=candidate,source_files=empty_files)
    finally:active.remove(key)
