"""Confirm an emitted DCS template against its version-bound native stream."""
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.changes import native_owner_paths, object_resources, partial_cf, predefined_rebinding
from crs_tools.changes import xml_metadata_references
from crs_tools.compiler import export_xml
from crs_tools.build import row_audit
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.exports import historical_types, partial_baseline
from crs_tools.formats import schema_content, xml_namespaces
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import compiled_graph, metadata_structure, metadata_type_sets, native_predefined_reader, native_streams
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace.timing import history_call


def _named_ids(names, source, files):
    """Use a name only to locate a candidate declaration. Resolve its UUID separately."""
    if not names:
        return {}
    result = {}
    if any(name.count('.') != 1 for name in names):
        raise historical_types.Unavailable('Nested named schema type')
    for parts in xml_metadata_references.type_provider_paths(names):
        if len(parts) != 1:
            raise historical_types.Unavailable('Nested DCS type provider')
        runtime,name = parts[0]
        kind = metadata_structure.xml_name(runtime)
        path = native_owner_paths.stored_path('Configuration','Configuration.xml',kind,name)
        if path not in files:
            raise historical_types.Unavailable('Missing DCS type declaration')
        xml = frozen_bytes(source,path,files[path])
        (actual,_,label),node = export_xml.declaration(xml.decode('utf-8-sig'))
        if (actual,label)!=(kind,name):
            raise ValueError('Foreign named schema declaration')
        for alias,value in compiled_graph.generated_type_aliases(dict(node=node)).items():
            if alias in names:
                if alias in result and result[alias] != value:
                    raise ValueError('Ambiguous named schema declaration')
                result[alias] = value
    if names != result.keys() or len(set(result.values()))!=len(names):
        raise ValueError('Missing or ambiguous named schema type')
    return result


_FORMS = {prefix+name+'Form' for prefix in ('Default','Auxiliary')
          for name in ('','Object','Folder','List','Choice','FolderChoice','Settings','Variant')}
_OPTIONAL = _FORMS | {'VariantsStorage','SettingsStorage','ExtDimensionTypes','Characteristics',
                      'InputByString','DataLockFields'}
_CHILDREN = {
    'Catalog': {'Attribute','Command','Form','TabularSection','Template'},
    'ChartOfAccounts': {'AccountingFlag','Attribute','Command','ExtDimensionAccountingFlag','Form','Template'},
    'Enum': {'EnumValue','Form'},
}


def _auxiliary(doc, text, kind, template=None):
    """Render a disposable type provider. No auxiliary row is eligible for publication."""
    owner = doc[0]
    props = owner.find(MD+'Properties')
    children = owner.find(MD+'ChildObjects')
    if owner.tag != MD+kind or props is None or kind not in ('Catalog','Enum','ChartOfAccounts','Report'):
        raise historical_types.Unavailable('Unsupported auxiliary schema declaration')
    if kind == 'Report':
        if not template or children is None or [n.text for n in children if n.tag==MD+'Template'] != [template]:
            raise ValueError('Unverified auxiliary template registration')
    elif children is not None:
        if any(n.tag not in {MD+tag for tag in _CHILDREN[kind]} for n in children):
            raise historical_types.Unavailable('Unsupported auxiliary schema child')
        children[:] = [n for n in children if kind=='Enum' and n.tag==MD+'EnumValue']
    # Preserve the type header, required scalar properties, Owners and enumeration values.
    for field in props:
        if not field.tag.startswith(MD):
            continue
        name = field.tag[len(MD):]
        if (name in _OPTIONAL
                or name=='MainDataCompositionSchema' and field.text
                and field.text.rsplit('.',1)[-1]!=template):
            field.clear()
    return xml_namespaces.render(doc,text).encode('utf-8-sig')


def context(left, right, record, route, key, source, files, *, index=None, touched=()):
    """Use only unchanged declarations of the selected predecessor, never the tip."""
    oid = route['owner_id']
    state = right.state
    root = state['root_id']
    if key != oid+'.0' or record['path'].removesuffix('.xml')+'/Ext/Template.xml' != route['path']:
        raise ValueError('Unexpected DCS template binding')
    if record['kind'] not in ('CommonTemplate', 'Template'):
        raise ValueError('Invalid template owner class')
    if 'Configuration.xml' not in files or left.state['entries'][root] != state['entries'][root]:
        return None
    original = frozen_bytes(source, route['path'], files[route['path']])
    prior, raw = left(key)[1], right(key)[1]
    schema_content.unpack(prior)
    schema_content.unpack(raw)
    builtins = set(metadata_type_sets.profile().values())
    previous = schema_content.type_ids(prior) - builtins
    wanted = schema_content.type_ids(raw) - builtins
    prior_names = schema_content.named_types(prior) - metadata_type_sets.profile().keys()
    names = schema_content.named_types(raw) - metadata_type_sets.profile().keys()
    if (names or prior_names) and index is None:
        return None
    ids = _named_ids(names | prior_names,source,files)
    prior_named = {name:ids[name] for name in prior_names}
    named = {name:ids[name] for name in names}
    explicit = set(wanted)
    previous.update(prior_named.values())
    wanted.update(named.values())
    required, dependencies, additional = {}, set(), set()
    if previous or wanted:
        if index is None:
            return None
        old, required = historical_types.resolve(index,source,left,right,touched,previous,wanted)
        for mapping,bindings in ((prior_named,old),(named,required)):
            if any(bindings[tid].alias != name for name,tid in mapping.items()):
                raise ValueError('Named DCS type differs from historical registration')
        if any(old[tid].owner != required[tid].owner for tid in previous & wanted):
            raise ValueError('Historical schema type reassigned to another owner')
        for view, bindings in ((left,old), (right,required)):
            owners = {item.owner for item in bindings.values()}
            closure = partial_cf.dependency_context(view.state['objects'],root,owners,view,state['platform'])
            if view is right:
                dependencies.update(uid for uid in closure - owners - {root}
                                    if state['objects'][uid]['parent_id']==root)
        # The paired structural projection can prove renames. This single-sided
        # conversion may use only declarations retained in the pinned tree.
        for tid,item in required.items():
            if (item.path not in files or left.state['entries'].get(item.owner) != state['entries'][item.owner]):
                return None
            if tid not in explicit:
                continue
            xml = frozen_bytes(source,item.path,files[item.path])
            additional.update(partial_cf.provider_paths(xml))
    try:
        paths = partial_cf.provider_paths(original, top_level=bool(named))
    except ValueError:
        return None
    paths.update(((item.kind,item.name),) for item in required.values())
    paths.update(additional)
    for uid, (kind, name, _) in historical_types.registered(right, dependencies).items():
        paths.add(((kind,name),))
    definitions, inputs, providers, aliases = [], {}, set(), {}
    declarations = {}
    parent = state['objects'][oid]['parent_id']
    if parent == root:
        definitions.append(record)
    else:
        # Keep the owning declaration and just the selected stored template.
        if (state['objects'][parent]['parent_id'] != root
                or left.state['entries'][parent] != state['entries'][parent]):
            return None
        name = record['path'].rsplit('/Templates/',1)[0]+'.xml'
        if name not in files:
            return None
        text = frozen_bytes(source, name, files[name]).decode('utf-8-sig')
        (kind, uid, label), _ = export_xml.declaration(text)
        if uid != parent:
            raise ValueError('Foreign DCS parent declaration')
        doc = row_audit.parse(text)
        children = doc[0].find(MD+'ChildObjects')
        if children is None:
            raise ValueError('Missing DCS registration')
        child, = [c for c in children if c.tag == MD+'Template' and c.text == record['name']]
        children[:] = [child]
        definitions.append(dict(kind=kind, name=label))
        if named and kind == 'Report':
            inputs[name] = _auxiliary(doc,text,kind,record['name'])
        else:
            inputs[name] = xml_namespaces.render(doc, text).encode('utf-8-sig')
        providers.add(uid)
    for parts in sorted(paths):
        if len(parts) != 1:
            return None
        (kind, name), = parts
        path = native_owner_paths.stored_path('Configuration', 'Configuration.xml', kind, name)
        if path not in files:
            return None
        xml = frozen_bytes(source, path, files[path])
        (actual, uid, label), node = export_xml.declaration(xml.decode('utf-8-sig'))
        if (actual, label) != (kind, name) or uid not in left.state['objects'] or uid not in state['objects']:
            raise ValueError('Foreign DCS provider')
        if uid in providers:
            return None
        if (left.state['entries'][uid] != state['entries'][uid]
                or left.state['objects'][uid] != state['objects'][uid]):
            return None
        declarations[uid] = kind,name,path
        partial_baseline.register_types(aliases, uid, partial_baseline.type_ids(node))
        providers.add(uid)
        definitions.append(dict(kind=kind, name=name))
        if named and kind in ('Catalog','Enum','ChartOfAccounts'):
            historical_types.verify_features(right,dict(id=uid,kind=kind,name=name,node=node))
            text = xml.decode('utf-8-sig')
            inputs[path] = _auxiliary(row_audit.parse(text),text,kind)
        else:
            inputs[path] = xml
    # Predefined values belong to the type provider. They never become template outputs.
    if explicit or named and schema_content.needs_predefined(raw):
        for uid, (kind, _, path) in declarations.items():
            for suffix, rule in native_streams.routes(kind).items():
                if rule['codec'] != 'Predefined':
                    continue
                stream = uid+suffix
                name = path[:-4]+'/Ext/Predefined.xml'
                if stream not in state['objects'][uid]['externals']:
                    if name in files:
                        raise ValueError('Foreign predefined provider file')
                    continue
                entry = index['entries'].get(stream)
                if (not entry or name not in files or entry['status'] != 'supported'
                        or left.state['entries'].get(stream) != state['entries'][stream]):
                    return None
                if entry['owner_id'] != uid or entry['outputs'] != [name]:
                    raise ValueError('Foreign predefined provider stream')
                raw = frozen_bytes(source,name,files[name])
                if native_predefined_reader.read(right(stream)[1],kind) != dict(predefined_rebinding.xml_values(raw).values()):
                    raise ValueError('Predefined type provider differs from native values')
                inputs[name] = raw
    if historical_types.registered(right, declarations) != declarations:
        raise ValueError('Unverified DCS provider registration')
    if any(len(aliases.get(value, ())) > 1 for value in wanted):
        raise ValueError('Ambiguous DCS type owner')
    if any(aliases.get(value) != [item.owner] for value,item in required.items()):
        raise ValueError('DCS declaration differs from resolved type owner')
    config = frozen_bytes(source, 'Configuration.xml', files['Configuration.xml'])
    inputs['Configuration.xml'] = row_audit.restricted_root(config, root, definitions)
    return providers, inputs, named


def _check_variants(root, raw):
    """Do not let the compiler synthesize omitted settings in the exported XML."""
    parts = schema_content.unpack(raw)
    schema = '{'+schema_content.SCHEMA+'}'
    settings = '{'+schema_content.SETTINGS+'}'
    native = row_audit.parse(parts[0].decode('utf-8-sig'))[0]
    expected = native.findall(schema+'settingsVariant')
    variants = root.findall(schema+'settingsVariant')
    if len(variants) != len(expected):
        raise ValueError('Exported DCS settingsVariant count differs')
    for index, (old, new) in enumerate(zip(expected, variants), 1):
        if (len(new.findall(settings+'name')) != 1
                or new.findtext(settings+'name') != old.findtext(settings+'name')
                or len(new.findall(settings+'settings')) != 1):
            raise ValueError(f'Exported DCS differs in Settings[{index}]')


def verify(driver, platform, inputs, record, route, key, raw, files, *, types=None):
    """Compile the actual exported file with an empty stored directory."""
    if key != route['owner_id']+'.0' or route['template_type'] != 'DataCompositionSchema':
        raise ValueError('Unexpected DCS stream')
    path = route['path']
    actual = files[path]
    root = row_audit.parse(actual.decode('utf-8-sig'))
    if root.tag != '{'+schema_content.SCHEMA+'}DataCompositionSchema':
        raise ValueError('Unexpected DCS XML root')
    _check_variants(root, raw)
    owner = record['path']
    staged = {**inputs, owner:files[owner], path:actual}
    with TemporaryDirectory(dir=driver.work) as temp:
        history_call('audit_rows')
        try:
            rebuilt = row_audit.compile_row(driver, Path(temp), staged, key, platform, family='kind body')
        except CompilationRejected as exc:
            reasons = (exc.report or {}).get('failure_reasons')
            if (isinstance(reasons, dict) and reasons and not exc.codes
                    and all(reason.split('|')[-1].strip().startswith(('unknown type ', 'unresolved reference ', 'unknown predefined item '))
                            for reason in reasons)):
                return False
            raise ValueError('DCS inverse compilation rejected for '+key) from exc
    return object_resources.source_values_equal(route, raw, rebuilt, require_schema=True, historical=True, types=types)
