"""Preserve Designer exchange settings around the ibcmd standalone codec."""
from xml.etree import ElementTree as E
from typing import NamedTuple, Optional
from pathlib import Path, PurePosixPath
import hashlib
import re
import uuid

import metadata_identifiers
import native_metadata as native
import native_resource_references
import xml_compare
import xml_metadata_references
import xml_namespaces


PATH='Ext/StandaloneConfigurationContent.bin'
Q='{'+xml_metadata_references.EXTERNAL+'}'
SELECTOR=Q+'ExchangePlanUUID'
SETTINGS=Q+'DataExchangeSettings'
OPTION_NAMES=('ExchangeOnChangeData','ExchangePeriod','TransactionCount','InactiveNodesCleanupTimeout')
DEFAULTS=('1','300','1000','0','0')


def settings(raw):
    """Read the known full settings block without touching the reference lists."""
    xml_compare.file_document(PATH,raw)
    root,scopes=xml_namespaces.parse(raw.decode('utf-8-sig'))
    blocks=root.findall(SETTINGS)
    if not blocks:return root,scopes,None,None
    if len(blocks)!=1:raise ValueError('Duplicate standalone DataExchangeSettings')
    block,=blocks
    allowed={SELECTOR,*(Q+name for name in OPTION_NAMES)}
    fields={node.tag:node.text for node in block}
    if (block.attrib or (block.text or '').strip() or len(fields)!=len(block)
            or fields.keys()-allowed or any(node.attrib or len(node) or (node.tail or '').strip() for node in block)
            or not allowed-{SELECTOR}<=fields.keys()):
        raise ValueError('Unsupported standalone DataExchangeSettings XML')
    flag=(fields[Q+OPTION_NAMES[0]] or '').strip()
    if flag not in ('true','false','1','0'):raise ValueError('Unsupported standalone ExchangeOnChangeData value')
    options=['1' if flag in ('true','1') else '0']
    for name in OPTION_NAMES[1:]:
        value=(fields[Q+name] or '').strip()
        if (not value or not value.isascii() or not value.isdecimal() or len(value)>10
                or int(value)>2147483647):
            raise ValueError('Unsupported standalone '+name+' value')
        options.append(str(int(value)))
    # In Designer's native v2 block the cleanup timeout follows a separate slot.
    options.insert(3,'0')
    return root,scopes,block.find(SELECTOR),options


def native_settings(layout):
    if layout.settings_index is None:return None
    values=[native.val(value) for value in layout.fields[layout.settings_index:]]
    if (values[4]!='0' or any(len(values[index])>10 or int(values[index])>2147483647 for index in (2,3,5))):
        raise ValueError('Unsupported standalone exchange settings for XML preparation')
    return values


def settings_need_restore(raw,source):
    """A default or already matching export needs no inverse compilation."""
    _,_,selector,options=settings(raw)
    values=native_settings(native_resource_references.standalone_layout(source))
    if values is None:return options is not None
    return (values[0]!=native.ZERO or bool(selector is not None and (selector.text or '').strip())
            or (options or list(DEFAULTS))!=values[1:])


def selector_id(data,qualified):
    kind,separator,name=qualified.partition('.')
    if not separator or kind!='ExchangePlan' or not name:
        raise ValueError('Standalone ExchangePlanUUID must name an ExchangePlan')
    cls=metadata_identifiers.class_id(kind)
    matches=[oid for oid,row in data['objects'].items() if (row['parent_id'],row['class_id'])==(data['root_id'],cls)
             and row['definition'] is not None and (row['definition']['kind'],row['definition']['name'])==(kind,name)]
    if len(matches)!=1:raise ValueError('Standalone ExchangePlanUUID has no unique registered target: '+qualified)
    return matches[0]


def retained_selector(data,source_data,oid,previous,target):
    """Resolve the same projected selector name across source and target."""
    if oid==native.ZERO or source_data is None or previous is None:return oid
    original=source_data['objects'].get(oid,{}).get('definition')
    if not original or original['kind']!='ExchangePlan':return oid
    current=data['objects'].get(oid)
    if current is not None and (current['definition'] is None or current['definition']['name']==original['name']):
        return oid
    qualified='ExchangePlan.'+original['name']
    if not all(any(item.findtext(Q+'Metadata')==qualified and item.findtext(Q+'Priority')=='LocalServer'
                   for item in tree.findall(Q+'PriorityItem')) for tree in (previous,target)):
        return oid
    if selector_id(source_data,qualified)!=oid:raise ValueError('Standalone selector name differs from its native source')
    return selector_id(data,qualified)


def retain_unaffected(key,target,source,previous,source_data,affected,*,decoder):
    """Keep a whole saved stream whose native references survive unchanged."""
    if source is None or previous is None or not xml_compare.file_equal(PATH,target,previous):return None
    refs=native_resource_references.unaffected_references('standalone-content',source,source_data['objects'].keys(),affected)
    if refs is None:return None
    result=dict(key=key,retained=True,source_sha256=hashlib.sha256(source).hexdigest(),
                retained_reference_ids=sorted(refs),retained_version=source_data['entries'][key]['version'])
    if not decoder:result['without_export']=True
    return result


def plan(data,key,target,source,previous=None,*,retain_without_export=False,source_data=None):
    """Resolve explicit settings and retain native values omitted by ibcmd."""
    if retain_without_export and source is not None and xml_compare.file_equal(PATH,target,previous):
        return dict(key=key,retained=True,source_sha256=hashlib.sha256(source).hexdigest(),without_export=True)
    try:old=native_settings(native_resource_references.standalone_layout(source)) if source is not None else None
    except (ValueError,IndexError,UnicodeError):
        if not xml_compare.file_equal(PATH,target,previous):raise
        return dict(key=key,retained=True,source_sha256=hashlib.sha256(source).hexdigest())
    current=old or [native.ZERO,*DEFAULTS]
    old_root,_,old_selector,old_options=settings(previous) if previous is not None else (None,None,None,None)
    root,_,new_selector,new_options=settings(target)
    explicit=new_selector is not None or old_selector is not None
    name=(new_selector.text or '').strip() if new_selector is not None else ''
    if explicit:desired=selector_id(data,name) if name else native.ZERO
    else:desired=retained_selector(data,source_data,current[0],old_root,root)
    if desired!=native.ZERO:
        row=data['objects'].get(desired,{})
        if (row.get('parent_id'),row.get('class_id'))!=(data['root_id'],metadata_identifiers.class_id('ExchangePlan')):
            raise ValueError('Standalone exchange plan is not a verified object of the configuration root')
    if explicit or old_options==current[1:]:
        options=new_options or list(DEFAULTS)
    elif new_options is None:
        options=current[1:]
    else:
        options=[present if present!=default else saved for present,default,saved in zip(new_options,DEFAULTS,current[1:])]
    extended=bool(new_options is not None or root.findall(Q+'UnusedItem') or root.findall(Q+'PriorityItem')
                  or desired!=native.ZERO or options!=list(DEFAULTS) or not target.endswith(b'\n'))
    return dict(key=key,selector=desired,name=name,extended=extended,options=options)


def project(raw,proof):
    """Give ibcmd a whole compatible XML file; the caller retains the original."""
    if proof.get('retained'):return raw
    root,scopes,_,_=settings(raw)
    block=root.find(SETTINGS)
    if block is not None:root.remove(block)
    if proof['name']:
        item=E.SubElement(root,Q+'PriorityItem')
        E.SubElement(item,Q+'Metadata').text=proof['name']
        E.SubElement(item,Q+'Priority').text='LocalServer'
    if root.findall(Q+'UnusedItem'):
        block=E.SubElement(root,SETTINGS)
        for name,value in zip(OPTION_NAMES,('true',*DEFAULTS[1:])):
            E.SubElement(block,Q+name).text=value
    projected=xml_namespaces.render(root,raw.decode('utf-8-sig'),scopes).encode('utf-8')
    return projected if proof['extended'] else projected+b'\n'


def install(compiled,proof):
    """Keep ibcmd's lists and bind the independently checked native settings."""
    layout=native_resource_references.standalone_layout(compiled)
    actual=native_settings(layout)
    if actual!=([native.ZERO,*DEFAULTS] if proof['extended'] else None):
        raise ValueError('Unexpected ibcmd standalone exchange settings')
    if not proof['extended']:return compiled
    plan_id=proof['selector']
    priority=list(layout.fields[layout.priority_index+1:layout.settings_index])
    if plan_id!=native.ZERO:
        alias=next((index for index in range(0,len(priority),2) if native.val(priority[index])==plan_id),None)
        if alias is None:raise ValueError('Whole standalone file must retain the exported exchange-plan reference')
        del priority[alias:alias+2]
    target=[plan_id,*proof['options']]
    if plan_id==native.ZERO and target==actual:return compiled
    fields=[*layout.fields[:layout.priority_index],native.atom(len(priority)//2),*priority,*map(native.atom,target)]
    raw=native.text_bytes([fields])
    verify(raw,proof)
    return raw


def verify(raw,proof,*,version=None):
    if proof.get('retained'):
        if hashlib.sha256(raw).hexdigest()!=proof['source_sha256']:
            raise ValueError('Retained standalone native bytes changed')
        if 'retained_reference_ids' in proof and (version!=proof['retained_version']
                or sorted(native_resource_references.standalone_content(raw))!=proof['retained_reference_ids']):
            raise ValueError('Retained standalone native version or references changed')
        return
    actual=native_settings(native_resource_references.standalone_layout(raw))
    if actual!=([proof['selector'],*proof['options']] if proof['extended'] else None):
        raise ValueError('Standalone exchange settings differ from the prepared file')


def contents(raw):
    """Compare known native lists after either exporter has reordered members."""
    layout=native_resource_references.standalone_layout(raw)
    fields=layout.fields
    used_end=2+int(native.val(fields[1]))
    used=sorted(native.val(value) for value in fields[2:used_end])
    if layout.settings_index is None:return used,[],[],None
    unused=sorted(native.val(value) for value in fields[used_end+1:layout.priority_index])
    priorities=sorted(native.val(value) for value in fields[layout.priority_index+1:layout.settings_index:2])
    return used,unused,priorities,native_settings(layout)


def reference_slots(tree, selector):
    """Keep the independent native lists and settings selector distinct."""
    slots = {}
    for kind in ('UsedItem', 'UnusedItem', 'PriorityItem'):
        values = {}
        for item in tree.findall(Q+kind):
            node = item.find(Q+'Metadata')
            if node is None or not node.text or (kind == 'PriorityItem' and item.findtext(Q+'Priority') != 'LocalServer'):
                continue
            values.setdefault(node.text.strip(), []).append(node)
        slots[kind] = values
    slots['Selector'] = {selector.text.strip(): [selector]} if selector is not None and selector.text else {}
    return slots


def project_names(names, old_raw, new_raw, read):
    """Refresh old readable names only in their verified native positions."""
    old_root, _, old_selector, _ = settings(old_raw)
    old_slots = reference_slots(old_root, old_selector)
    if not any(names.renamed.keys() & values.keys() for values in old_slots.values()):
        return old_raw, new_raw
    used, unused, priorities, values = contents(read())
    selector = values[0] if values else native.ZERO
    scopes = {'UsedItem': set(used), 'UnusedItem': set(unused), 'PriorityItem': set(priorities),
              'Selector': {selector}}
    if old_selector is None and selector != native.ZERO:
        # An ibcmd export can represent the exchange plan as a LocalServer priority.
        scopes['PriorityItem'].add(selector)
    new_root, _, new_selector, _ = settings(new_raw)
    new_slots = reference_slots(new_root, new_selector)
    before, proven, renames = {}, {}, {}
    for slot, old in old_slots.items():
        for label in old.keys() & names.renamed.keys():
            if names.old[label][2] or not (final := names.change(label, scopes[slot])):
                continue
            proven[slot, label] = final
            renames[label] = final
            if label in new_slots[slot] and final in new_slots[slot]:
                continue
            before.update((node, final) for node in old[label])
    after = {}
    for slot, new in new_slots.items():
        for label in new.keys() & renames.keys():
            if label in old_slots[slot] and (slot, label) not in proven:
                continue
            final = renames[label]
            if final not in new and (slot != 'Selector' or final.startswith('ExchangePlan.')):
                after.update((node, final) for node in new[label])
    return (xml_metadata_references.replace_values(old_raw, old_root, before),
            xml_metadata_references.replace_values(new_raw, new_root, after))


def project_complete_names(names, before, bindings, baseline_files, target_files):
    key = bindings.get(PATH)
    if key is None or key not in before or PATH not in target_files:
        return {}, {}
    old, new = baseline_files[PATH], target_files[PATH]
    original, effective = project_names(names, old, new, lambda: before[key])
    return ({PATH: original} if original != old else {}, {PATH: effective} if effective != new else {})


def project_covered_names(names, data, target, frozen, originals, read):
    from partial_compilation import frozen_file
    from partial_resource_files import root_resource_routes

    if PATH not in originals:
        return {}
    file = data['files'].get(PATH)
    if file is None or file['owner_ids'] != [data['root_id']]:
        return {}
    for key, route in root_resource_routes(data).items():
        if route['codec'] != 'StandaloneContent' or route['path'] != PATH:
            continue
        current = target['entries'].get(key, {})
        if current.get('owner_id') != data['root_id'] or current.get('outputs') != [PATH]:
            return {}
        original = frozen_file(frozen, PATH, file).read_bytes()
        raw = originals[PATH]
        _, effective = project_names(names, original, raw, lambda: read(key))
        return {PATH: effective} if effective != raw else {}
    return {}


def restore_settings(raw,source,oid,collections,descriptions):
    """Restore public XML from the verified native lists and ibcmd rendering."""
    used,unused,priorities,values=contents(source)
    tree,scopes,_,options=settings(raw)
    if tree.tag!=Q+'StandaloneContent' or len(tree.findall(Q+'UsedItem'))!=len(used) or len(tree.findall(Q+'UnusedItem'))!=len(unused):
        raise ValueError('Compiler omitted standalone content references')
    items=tree.findall(Q+'PriorityItem')
    alias_count=int(values is not None and values[0]!=native.ZERO)
    if len(items)!=len(priorities)+alias_count:
        raise ValueError('Compiler omitted standalone priorities')
    if values is None:
        if options is not None:raise ValueError('Unexpected compact standalone settings')
        return raw

    qualified=None
    if alias_count:
        selector=uuid.UUID(values[0])
        target=str(selector)
        class_id=metadata_identifiers.class_id('ExchangePlan')
        row=descriptions.get(target,{})
        name=row.get('name','')
        if (row.get('class_id'),row.get('parent_id'))!=(class_id,oid) or not re.fullmatch(r'[^\W\d]\w{0,79}',name):
            raise ValueError('Standalone exchange-plan identity is unavailable')
        if not any(group['class_id']==class_id and target in group['ids'] for group in collections):
            raise ValueError('Standalone exchange plan is absent from its root collection')
        qualified='ExchangePlan.'+name
        aliases=[item for item in items if item.findtext(Q+'Metadata')==qualified and item.findtext(Q+'Priority')=='LocalServer']
        if len(aliases)!=sum(uuid.UUID(value)==selector for value in priorities)+1:
            raise ValueError('Compiler standalone exchange-plan alias is not proven')
        tree.remove(aliases[-1])
    block=tree.find(SETTINGS)
    if block is not None:tree.remove(block)
    block=E.SubElement(tree,SETTINGS)
    if qualified is not None:E.SubElement(block,SELECTOR).text=qualified
    for name,value in zip(OPTION_NAMES,('true' if int(values[1]) else 'false',values[2],values[3],values[5])):
        E.SubElement(block,Q+name).text=value
    return xml_namespaces.render(tree,raw.decode('utf-8-sig'),scopes).encode('utf-8')


def incoming_file(data,key,raw,source,body,platform):
    """Recover Designer settings and prepare a whole file for inverse compilation."""
    from native_configuration_reader import stored_collections

    root=data['root_id'];layout=native_resource_references.standalone_layout(source)
    values=native_settings(layout);collections=[];descriptions={}
    _,_,selector,_=settings(raw)
    if selector is None:
        if values is not None and values[0]!=native.ZERO:
            oid=values[0];row=data['objects'].get(oid,{});definition=row.get('definition') or {}
            class_id=metadata_identifiers.class_id('ExchangePlan')
            records=native.Parser(body.decode('utf-8-sig')).documents()
            collections=[dict(class_id=class_id,ids=stored_collections(records,root,platform).get(class_id,()))]
            descriptions[oid]=dict(class_id=row.get('class_id'),parent_id=row.get('parent_id'),name=definition.get('name',''))
        raw=restore_settings(raw,source,root,collections,descriptions)
    proof=plan(data,key,raw,source,raw)
    return raw,project(raw,proof),proof


class ConfigurationResource(NamedTuple):
    key: str
    raw: Optional[bytes]
    version: Optional[str]
    proof: dict
    projected: Optional[bytes]


def configuration_scope(records,files,root,*,include_context):
    """Use the normal bootstrap declaration index for a complete target tree."""
    import configuration_export
    import object_resources
    import repository_cache

    objects={}
    for oid,record in records.items():
        if not include_context and record['kind']!='ExchangePlan':continue
        definition={name:record[name] for name in ('kind','name','path')}
        objects[oid]=dict(parent_id=record['parent_id'],class_id=configuration_export.class_id(record,records),
                          definition=definition)
    if not include_context:return dict(root_id=root,objects=objects)
    entries={}
    for key,route in object_resources.routes(records).items():
        entries[key]=dict(outputs=[name for name in records[route['owner_id']]['files'] if object_resources.matches(route,name)])
    return dict(root_id=root,objects=objects,entries=entries,
                files={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw)) for name,raw in files.items()})


def restore_complete_source(compiler_request,cf,directory,state,files,records,key):
    """Restore a complete source export whose native settings were not rendered."""
    from ibcmd_backend import Compiler
    from partial_incoming import restore_standalone_baseline

    root=state['root_id'];scope=configuration_scope(records,files,root,include_context=True)
    scope['files'][PATH]['owner_ids']=[root]
    scope['entries'][key].update(owner_id=root,status='supported')
    with Compiler(compiler_request) as compiler:
        restore_standalone_baseline(scope,directory,cf,compiler,state['platform'],key,state['entries'][key])
    files[PATH]=(directory/PATH).read_bytes()


def prepare_configuration(compiler,before,source_files,files,records,bindings,root,directory,platform,*,rebind=(),source_records=None):
    """Compile only the resource in its target declaration context."""
    if PATH not in source_files and PATH not in files:return None
    import bootstrap_context
    import ibcmd_backend
    import native_streams
    import object_resources
    import repository_cache
    from export_snapshot import write_files

    routes=object_resources.routes({root:records[root]})
    key,=(key for key,route in routes.items() if route['path']==PATH)
    old=before.get(key)
    if (PATH in source_files)!=(bindings.get(PATH)==key and old is not None):
        raise ValueError('Standalone source file and native record have different ownership')
    if PATH not in files:return ConfigurationResource(key,None,None,dict(key=key,removed=True),None)
    changed=(not xml_compare.file_equal(PATH,files[PATH],source_files.get(PATH))
             or bool(old is not None and rebind and native_resource_references.standalone_content(old)&rebind))
    data=configuration_scope(records,files,root,include_context=changed)
    modules={name for name,route in routes.items() if route['codec']=='Module' and (
        route['path'] in files or str(PurePosixPath(route['path']).with_suffix('.bin')) in files)}
    decoder=native_streams.decoder_context('Configuration',{key},modules,required=False)
    source_data=configuration_scope(source_records,source_files,root,include_context=False) if changed and rebind and source_records else None
    proof=plan(data,key,files[PATH],old,source_files.get(PATH),retain_without_export=not decoder and not changed,source_data=source_data)
    projected=project(files[PATH],proof)
    if not changed:
        verify(old,proof)
        return ConfigurationResource(key,old,repository_cache.versions(before['versions'])[key],proof,projected)
    inputs,_=bootstrap_context.build(data,directory,set(),{PATH:projected},project_subsystems=True)
    tree=compiler.work/'standalone-source';output=compiler.work/'standalone.cf'
    write_files(tree,inputs,exclusive=True)
    compiler.execute('cf','bootstrap',tree,output,'--platform',platform,'--base-free')
    compiled=ibcmd_backend.read_records(output,{key,'versions'})
    raw=install(compiled[key],proof)
    if old is not None and contents(old)==contents(raw):
        return ConfigurationResource(key,old,repository_cache.versions(before['versions'])[key],proof,projected)
    return ConfigurationResource(key,raw,repository_cache.versions(compiled['versions'])[key],proof,projected)


def configure_image(image,resource,*,include):
    """Keep the service version inventory coherent when replacing this row."""
    from compiled_image import ImageEdits

    key=resource.key
    raw=resource.raw if include else None
    if raw is None and key not in image:return image
    version=resource.version if include else None
    result=ImageEdits(image)
    if raw is None:
        result.discard(key)
    else:
        result[key]=raw
    result['versions']=version_record(image['versions'],key,version)
    return result


def version_record(raw,key,version):
    from repository_cache import versions

    values=versions(raw)
    if version is None:values.pop(key,None)
    else:values[key]=version
    atoms=[native.atom(1),native.atom(len(values))]
    for name,value in sorted(values.items()):atoms.extend((native.atom(name,True),native.atom(value)))
    return native.text_bytes([atoms])


def restore_configuration_export(image,prepared,received,proof):
    """Supply a confirmed whole file when ibcmd cannot export its unchanged stream."""
    if proof and proof.get('without_export') and PATH not in received:
        if proof['key'] not in image or PATH not in prepared:
            raise ValueError('Missing verified standalone record or frozen file')
        verify(image[proof['key']],proof)
        received[PATH]=prepared[PATH]


def verify_configuration(image,prepared,received,proof):
    key=proof['key']
    if proof.get('removed'):
        if key in image or PATH in received or PATH in prepared:
            raise ValueError('Removed standalone file or native row is still present')
        return
    if key not in image or PATH not in received or PATH not in prepared:
        raise ValueError('Missing standalone file or native row for complete verification')
    expected=prepared[PATH]
    if not proof.get('retained') or proof.get('source_sha256'):verify(image[key],proof)
    expected=project(expected,proof)
    if not xml_compare.file_equal(PATH,expected,received[PATH]):
        raise ValueError('Received standalone export differs from the submitted file')
