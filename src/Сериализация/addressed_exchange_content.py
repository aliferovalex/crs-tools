"""Compiler context for native members in addressed ExchangePlan resources."""
from typing import NamedTuple
from pathlib import Path
import copy

import metadata_identifiers
import native_metadata as native
import native_owner_paths
import native_streams
from native_resource_references import exchange_plan_modes
import partial_exchange_content as content
import partial_role_rights


class Resource(NamedTuple):
    path: str
    before: dict
    after: dict


def registered_owner(context,key):
    data=context.data
    definition=data['objects'][key]['definition']
    if not definition:raise ValueError('Exchange plan participant has no canonical metadata path: '+key)
    chain=native_owner_paths.owner_chain(data,key)
    path=definition['path']
    actual=list(native_owner_paths.declarations(data,lambda oid:(None,context.read({oid})[oid]),
        context.request['platform'],[chain],{path},label='Addressed exchange plan'))
    if actual!=[(key,definition['kind'],definition['name'],path)]:
        raise ValueError('Addressed exchange participant differs from its native registration: '+path)
    return '.'.join(kind+'.'+data['objects'][oid]['definition']['name'] for oid,kind,_ in chain)


class Participants:
    def __init__(self,context,structure):
        self.context=context
        self.platform=context.request['platform']
        self.selected=set(structure['plan']['object_ids'])
        self.resources={}
        self.bound={}
        self.declarations={}
        cls=metadata_identifiers.class_id('ExchangePlan')
        for path,raw in structure['files'].items():
            if not path.endswith(content.CONTENT_PATH):continue
            owners=structure['plan']['submitted_files'][path]['owner_ids']
            if len(owners)!=1:continue
            oid,=owners
            row=structure['data']['objects'][oid]
            definition=row['definition']
            if row['class_id']!=cls or not definition or path!=definition['path'][:-4]+content.CONTENT_PATH:continue
            key=oid+content.SUFFIX
            prior=context.data['entries'].get(key)
            before={}
            if prior is not None:
                if prior['status']!='supported' or len(prior['outputs'])!=1:continue
                old_path,=prior['outputs']
                before=content.members(old_path,(context.frozen/old_path).read_bytes())
            after=content.members(path,raw)
            if before is not None and after is not None:self.resources[key]=Resource(path,before,after)

    def read_record(self,key):
        return None,self.context.read({key})[key]

    def bind(self,key,*,previous=False):
        if key in self.selected or not self.resources:return None
        data=self.context.data
        definition=data['objects'][key]['definition']
        if not definition or definition['kind'] not in partial_role_rights.CONTEXT_KINDS:return None
        selector=definition['kind']+'.'+definition['name']
        if not any(selector in (resource.before if previous else resource.after)
                   for resource in self.resources.values()):return None
        if key not in self.bound:
            if registered_owner(self.context,key)!=selector:
                raise ValueError('Addressed exchange participant differs from its native registration: '+selector)
            self.bound[key]=dict(owner_id=key,selector=selector,**definition)
        return self.bound[key]

    def declaration(self,key):
        if key in self.declarations:return self.declarations[key]
        row=self.bind(key)
        if row is None:return None
        data=self.context.data
        objects=dict(data['objects'])
        objects[key]=dict(objects[key],definition=None)
        _,files,used=partial_role_rights.compiler_owner_context(dict(data,objects=objects),{},None,self.platform,{},
            extra_targets=[row],read_record=self.read_record)
        if used!={key}:raise ValueError('Addressed exchange participant requires additional native declarations')
        self.declarations[key]=files[row['path']]
        return self.declarations[key]

    def verify_usage(self,used,reasons):
        for key in used & self.declarations.keys():
            selector=self.bound[key]['selector']
            allowed={'submitted '+resource.path+': MDObjectRef' for resource in self.resources.values()
                     if selector in resource.after}
            if not reasons[key]<=allowed:
                raise ValueError('Native-only exchange participant is also required outside Content.xml: '+selector)

    def verify(self,before,after):
        if not self.bound:return {}
        proof={}
        for key,resource in self.resources.items():
            sides={}
            for side,expected,records in (('before',resource.before,before),('after',resource.after,after)):
                bindings={row['selector']:dict(owner_id=oid,mode=expected[row['selector']])
                          for oid,row in sorted(self.bound.items()) if row['selector'] in expected}
                content.verify_modes(key,records.get(key),bindings,self.bound)
                sides[side]=bindings
            if any(sides.values()):proof[key]=dict(path=resource.path,**sides)
        return proof


def native_owner_route(context,snapshot):
    row=context.data['objects'][context.oid]
    definition=row['definition']
    if not definition or definition['kind']!='ExchangePlan':return None
    path=definition['path'][:-4]+content.CONTENT_PATH
    modules=module_routes(context.oid,definition)
    if path not in snapshot or not snapshot.keys()<={path,*(row['path'] for row in modules.values())}:return None
    return dict(owner_id=context.oid,owner_name=definition['name'],kind='ExchangePlan',
                codec='ExchangePlanContent',declaration=definition['path'],path=path)


def module_routes(oid,definition):
    return {oid+suffix:dict(rule,owner_id=oid,kind=definition['kind'],path=native_streams.export_path(definition,rule))
            for suffix,rule in native_streams.routes(definition['kind']).items() if rule['codec']=='Module'}


def member_ids(context,names,old):
    """Resolve selectors in the pinned graph before reading the matching bodies."""
    data=context.data
    candidates={name:[] for name in names}
    endings={'.'.join(name.split('.')[-2:]) for name in names}
    for oid,row in data['objects'].items():
        definition=row['definition']
        if not definition or definition['kind']+'.'+definition['name'] not in endings:continue
        chain=native_owner_paths.owner_chain(data,oid)
        if not chain or any(data['objects'][key]['definition'] is None for key,_,_ in chain):continue
        selector='.'.join(kind+'.'+data['objects'][key]['definition']['name'] for key,kind,_ in chain)
        if selector in candidates:candidates[selector].append(oid)
    for name,ids in candidates.items():
        if len(ids)!=1:raise ValueError('Unresolved or ambiguous exchange plan participant: '+name)
    selected={name:ids[0] for name,ids in candidates.items()}
    needed=set(old)|set(selected.values())
    if not needed<=data['objects'].keys():
        raise ValueError('Native exchange plan content names a participant outside the pinned graph')
    context.load_bodies(needed)
    registered={oid:registered_owner(context,oid) for oid in sorted(needed)}
    if any(registered[oid]!=name for name,oid in selected.items()):
        raise ValueError('Exchange plan participant differs from its pinned native name')
    return selected,registered


def temporary_declarations(context,route,key,participants):
    data=context.data
    rows=[dict(owner_id=oid,**data['objects'][oid]['definition']) for oid in sorted(participants-{context.oid})
          if data['objects'][oid]['definition']['kind'] in partial_role_rights.CONTEXT_KINDS]
    hidden={context.oid,*(row['owner_id'] for row in rows)}
    virtual=dict(data,objects={**data['objects'],
        **{oid:dict(data['objects'][oid],definition=None) for oid in hidden}})
    platform=context.request['platform']
    virtual,files=native_owner_paths.compiler_resource_owners(virtual,{},None,platform,{key:route},read_records=context.read)
    virtual,files,_=partial_role_rights.compiler_owner_context(virtual,files,None,platform,{},
        extra_targets=rows,read_record=lambda oid:(None,context.read({oid})[oid]))
    return virtual,files


def stream_file(request,route,key,image,owner_xml):
    import scoped_cf_export

    files=scoped_cf_export.selected(Path(request['executable']),request['platform'],image,route['owner_id'],
        {key},dict(collections=[]),{},kind=route['kind'],definition=route['declaration'],expected_name=route['owner_name'],
        native_owner_xml=owner_xml)
    if files.keys()-{route['declaration']}!={route['path']}:raise ValueError('Unexpected exchange plan content export')
    return files[route['path']]


def verify_modules(compiler,routes,old,compiled,target):
    import module_commit
    import xml_compare

    original,updates={},{}
    for key,route in routes.items():
        path=route['path']
        previous=old.get(key)
        expected=target[path]
        baseline=module_commit.source_text(previous).encode('utf-8-sig') if previous is not None else None
        if baseline is not None:original[path]=baseline
        if xml_compare.file_equal(path,baseline,expected) or (baseline is None and not expected.decode('utf-8-sig')):
            continue
        candidate=compiled.get(key)
        if candidate is None or not xml_compare.file_equal(path,module_commit.source_text(candidate).encode('utf-8-sig'),expected):
            raise ValueError('Addressed exchange plan module differs from whole target file: '+path)
        if previous is not None:
            recovered=module_commit.recover_source_info(compiler,compiler.work/key,previous,candidate,baseline,expected)
            if recovered is not None:candidate=native.inflate(recovered.read_bytes())
        updates[key]=candidate
    return original,updates


def prepare_native_owner(request,context,working,snapshot,work,route):
    import addressed_root_resources
    import bootstrap_context
    import compiled_metadata
    import ibcmd_backend
    import metadata_targets
    import module_commit
    import native_content
    import native_references
    import object_commit
    from object_lifecycle import Selection
    import partial_baseline
    import partial_compilation
    import partial_dependencies
    import resource_limits as limits
    import xml_compare

    oid=context.oid
    key=oid+content.SUFFIX
    path=route['path']
    platform=request['platform']
    registered_owner(context,oid)
    frame=context.frames[oid]
    compiled_metadata.verify_update_owner(frame,oid,context.objects,context.root,platform,
        lambda parent:context.read({parent})[parent])
    definition=context.data['objects'][oid]['definition']
    modules={name:row for name,row in module_routes(oid,definition).items() if row['path'] in snapshot}
    routes={key:route,**modules}
    target={name:partial_compilation.frozen_file(working,name,row).read_bytes() for name,row in snapshot.items()}
    for row in modules.values():
        raw=target[row['path']]
        if len(raw)>limits.get('module_bytes'):raise ValueError('Addressed BSL exceeds module_bytes')
        module_commit.text(raw.decode('utf-8-sig'))
    requested=content.members(path,target[path])
    if requested is None or any(value not in content.MODES for value in requested.values()):
        raise ValueError('Unsupported whole exchange plan Content.xml')
    versions=context.rows[oid]['externals']
    old=context.read(routes.keys() & versions.keys())
    previous=old.get(key)
    compiler_name='ibcmd-bootstrap-addressed-exchange-content'
    compile_content=previous is not None or bool(requested)
    if not compile_content and not modules:
        if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed exchange plan inputs changed during preparation')
        review=addressed_root_resources.local_review({},target,{}, {})
        review['compiler']=compiler_name
        return dict(has_changes=False,source_files={},target_files=target,review=review)
    old_modes=exchange_plan_modes(previous) if previous is not None else {}
    selected,registered=member_ids(context,requested,old_modes)
    virtual,files=temporary_declarations(context,route,key,registered.keys())
    targets={name:raw for name,raw in target.items() if name!=path or compile_content}
    virtual,inputs=bootstrap_context.root_context_inputs(virtual,context.image[context.root],platform,targets,with_dependencies=True)
    selection=Selection(context,dict(data=virtual,plan=dict(new_ids=[],object_ids=[]),files=inputs),
        context_root=True,compiler_declarations=files)
    selection.include(oid,'native exchange plan owner')
    for participant in old_modes:selection.include(participant,'original exchange participant')
    selection.closure()
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                 compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options,base_free=True) as compiler:
        image=addressed_root_resources.compile_members(compiler,platform,work,'exchange-content',selection.files())
        original,updates=verify_modules(compiler,modules,old,image,target)
    if compile_content and key not in image:raise ValueError('Compiler omitted the addressed exchange plan content stream')
    compiled=image.get(key)
    modes=exchange_plan_modes(compiled) if compile_content else {}
    if modes!={selected[name]:content.MODES[mode] for name,mode in requested.items()}:
        raise ValueError('Compiled exchange plan participant or AutoRecord differs from the submitted file')
    owner_xml=files[route['declaration']]
    if compile_content:
        rendered=stream_file(request,route,key,image,owner_xml)
        if not xml_compare.file_equal(path,rendered,target[path]):
            raise ValueError('Addressed exchange plan reverse export differs from whole target file: '+path)
    mode_names={code:name for name,code in content.MODES.items()}
    original_modes={registered[member]:mode_names[mode] for member,mode in old_modes.items()}
    if previous is not None:
        source=addressed_root_resources.source_members(image,{key:previous},versions)
        original[path]=stream_file(request,route,key,source,owner_xml)
        if content.members(path,original[path])!=original_modes:
            raise ValueError('Addressed exchange plan source export differs from the native membership')
    if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed exchange plan inputs changed during preparation')
    if compile_content and not xml_compare.file_equal(path,original.get(path),target[path]):updates[key]=compiled
    review=addressed_root_resources.local_review(original,target,updates,routes)
    review['compiler']=compiler_name
    if not updates:return dict(has_changes=False,source_files=original,target_files=target,review=review)
    review['exchange_plan_target_context']={key:dict(path=path,before={
        registered[member]:dict(owner_id=member,mode=mode_names[mode]) for member,mode in old_modes.items()},
        after={name:dict(owner_id=selected[name],mode=mode) for name,mode in requested.items()})}
    body=context.image[oid]
    docs=copy.deepcopy(frame.docs)
    if modes.keys()!=old_modes.keys():
        state=dict(root_id=context.root,objects=context.rows)
        def native_generated(member):
            identity,=metadata_targets.index({member:context.objects[member]}).targets
            entry=native_references.Entry(identity,context.image[member],native_references.feature_ids(context.objects[member][0]))
            kind=metadata_identifiers.class_labels()[identity.class_id]
            return native_references.known_generated_ids(entry,kind,platform)
        rows={**context.data['objects'],**{member:dict(context.data['objects'][member],definition=None) for member in old_modes}}
        docs[0][14],_=partial_dependencies.reconcile_opaque_resource_links(dict(context.data,objects=rows),state,
            context.objects,context.rows,oid,body,{key:(set(old_modes),set(modes))},None,context.frozen,
            read_source=context.read,owner_kind='ExchangePlan',native_generated=native_generated)
    entry=native_content.compiled_stream_updates(docs,frame.saved,body,oid,updates)
    bound=native_content.BoundChanges({oid:entry},updates,original,target,review)
    return object_commit.finalize_bound(request,context,bound)
