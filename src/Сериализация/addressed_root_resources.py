"""Compile whole root resources using an addressed, read-only compiler context."""
from pathlib import Path

import bootstrap_context
import export_snapshot
import external_dependencies
import ibcmd_backend
import module_commit
from native_content import BoundChanges
import native_metadata as native
import object_changes
import object_resources
import partial_baseline
import partial_compilation
from partial_resource_files import ROOT_RESOURCE_PLAN,root_resource_inputs,root_resource_requests
import resource_limits as limits
import scoped_cf_export
import standalone_exchange
import xml_compare


def scoped_files(request,root,members,keys,routes):
    """Decode selected native streams with the compiler's temporary root."""
    if not keys:return {}
    result=scoped_cf_export.selected(Path(request['executable']),request['platform'],members,root,keys,
        dict(collections=[]),{},kind='Configuration',definition='Configuration.xml',
        expected_name='CRSResourceContext',
        exact_streams={key for key in keys if routes[key]['codec']=='Help'})
    del result['Configuration.xml']
    return result


def compile_members(compiler,platform,work,name,files):
    directory=work/name
    export_snapshot.write_files(directory,files,exclusive=True)
    candidate=directory.with_suffix('.cf')
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    records,_=ibcmd_backend.record_fingerprints(candidate)
    return ibcmd_backend.read_records(candidate,records)


def source_members(members,old,versions):
    projected={**members,**old}
    for key in old:
        projected['versions']=standalone_exchange.version_record(projected['versions'],key,versions[key])
    return projected


def local_review(original,target,updates,routes):
    affected={name for name in original.keys()|target.keys()
              if any(object_resources.matches(routes[key],name) for key in updates)}
    changed=sorted(name for name in affected&target.keys()
                   if not xml_compare.file_equal(name,target[name],original.get(name)))
    deleted=sorted(affected-target.keys())
    difference=[]
    for name in sorted(set(changed)|set(deleted)):
        left=original.get(name,b'')
        right=target.get(name,b'')
        try:difference.append(object_changes.text_diff(left.decode('utf-8-sig'),right.decode('utf-8-sig'),name))
        except UnicodeDecodeError:difference.append('Binary file '+name+' changed\n')
    return dict(has_changes=bool(updates),changed_files=changed,deleted_files=deleted,diff=''.join(difference),
                compiler='ibcmd-bootstrap-addressed-root-resources',complete_cf_required=False,captured=False,committed=False,
                changed_records=sorted(updates))


def prepare(request,context,working,snapshot,slots,work,removal_plan):
    import object_commit
    from object_lifecycle import native_root_feature,root_resource_removals

    feature=native_root_feature(context)
    removed=root_resource_removals(context,snapshot,working,native_owner_ids={context.root,feature},plan=removal_plan)
    bound=bind(request,context,working,snapshot,slots,work,feature,removed)
    if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
    return object_commit.finalize_bound(request,context,bound)


def bind(request,context,working,snapshot,slots,work,feature,removed):
    from object_lifecycle import Selection,bind_root_resources,record_root_resource_removals

    root=context.root
    body=context.image[root]
    versions=context.rows[root]['externals']
    routes={}
    for suffix,rule in slots.items():
        key=feature+suffix
        existing={name for name in versions if name.endswith(suffix)}
        if existing and existing!={key}:
            raise ValueError('Root resource has no unique native slot: '+rule['path'])
        routes[key]=dict(rule,owner_id=root,kind='Configuration')
    target={name:partial_compilation.frozen_file(working,name,row).read_bytes()
            for name,row in snapshot.items() if name!=ROOT_RESOURCE_PLAN}
    for route in routes.values():
        if route['codec']=='Module':
            raw=target[route['path']]
            if len(raw)>limits.get('module_bytes'):raise ValueError('Addressed BSL exceeds module_bytes')
            module_commit.text(raw.decode('utf-8-sig'))
    # One root snapshot must prove the old payload of every stream in the final delta.
    old=context.read((routes.keys()&versions.keys())|removed.keys())
    native_snapshot=context.encoded[root]
    editable={key:old[key] for key in routes.keys()&old.keys()}
    assets={identity:dict(kind='Configuration',object_id=root) for identity in (root,feature)}
    refs=external_dependencies.stream_references('Configuration',root,body,editable,assets)
    features={native.val(value):oid for oid,docs in context.objects.items() for value in docs[0][13][1:]}
    dependencies={value if value in context.objects else features.get(value) for value in refs}-{None,root}
    virtual,inputs=bootstrap_context.root_context_inputs(context.data,body,request['platform'],target,with_dependencies=True)
    selection=Selection(context,dict(data=virtual,plan=dict(new_ids=[],object_ids=[]),files=inputs),
        context_root=True,project_subsystems=any(row['codec'] in ('StandaloneContent','CommandInterface') for row in routes.values()))
    for oid in sorted(dependencies):selection.include(oid,'original root resource')
    exchange=next((key for key,row in routes.items() if row['codec']=='StandaloneContent'),None)
    if exchange is not None:
        _,_,selector,_=standalone_exchange.settings(target[standalone_exchange.PATH])
        if selector is not None and (selector.text or '').strip():
            selection.include(standalone_exchange.selector_id(context.data,selector.text.strip()),'target standalone exchange plan')
    selection.closure()
    planned=selection.files()
    clearing=object_resources.clear_intents(dict(routes=routes),target)
    if any(routes[key]['files']!={routes[key]['path']} for key in clearing):
        raise ValueError('Empty root resource has supplied companion files')
    for key in clearing:planned.pop(routes[key]['path'])
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                 compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options,base_free=True) as compiler:
        original={}
        if editable:
            decoder=compile_members(compiler,request['platform'],work,'root-resource-decoder',
                                    {name:raw for name,raw in planned.items() if name not in target})
            original=scoped_files(request,root,source_members(decoder,editable,versions),editable.keys(),routes)
            if exchange in old:
                path=standalone_exchange.PATH
                original[path],_,_=standalone_exchange.incoming_file(context.data,exchange,original[path],old[exchange],
                                                                     body,request['platform'])
        expected=dict(target)
        proof=None
        if exchange is not None:
            path=standalone_exchange.PATH
            proof=standalone_exchange.plan(context.data,exchange,target[path],old.get(exchange),original.get(path))
            planned[path]=standalone_exchange.project(target[path],proof)
            expected[path]=planned[path]
        compiled=compile_members(compiler,request['platform'],work,'root-resource-target',planned)
        if proof is not None:
            if exchange not in compiled:raise ValueError('Compiler omitted the submitted standalone content stream')
            if proof.get('retained'):compiled[exchange]=old[exchange]
            else:compiled[exchange]=standalone_exchange.install(compiled[exchange],proof)
            standalone_exchange.verify(compiled[exchange],proof)
        keys=routes.keys()&compiled.keys()
        rendered=scoped_files(request,root,compiled,keys,routes)
    bindings={name:dict(owner_id=root,streams=[key]) for key,row in routes.items() for name in row['files']}
    rendered,_=object_resources.normalize_empty_exports(dict(routes=routes,files=bindings),expected,rendered,compiled,{})
    mismatch=sorted(name for name in rendered.keys()|expected.keys()
                    if not xml_compare.file_equal(name,expected.get(name),rendered.get(name)))
    if mismatch:raise ValueError('Addressed root resource reverse export differs from whole target files: '+', '.join(mismatch))
    updates=dict.fromkeys(removed)
    for key,row in routes.items():
        new=None if key in clearing else compiled.get(key)
        previous=old.get(key)
        if key not in clearing:
            files=row['files']
            if files=={name for name in original if object_resources.matches(row,name)} and all(
                    xml_compare.file_equal(name,target[name],original[name]) for name in files):continue
            if (row['codec']=='StandaloneContent' and previous is not None and new is not None
                    and standalone_exchange.contents(previous)==standalone_exchange.contents(new)):continue
            if previous is None and object_resources.empty_file(row,target[row['path']]):continue
            if previous is not None and new is None:
                raise ValueError('Compiler omitted an existing root resource slot: '+row['path'])
        if new!=previous:updates[key]=new
    review=local_review(original,target,updates,{**routes,**removed})
    record_root_resource_removals(review,removed,versions)
    if exchange in updates:review['standalone_exchange']=proof
    return bind_root_resources(request,context,{root:body,**old},updates,original,target,review,
                               native_snapshot=native_snapshot)


def prepare_with_objects(request,context,working,snapshot,work):
    """Join independent compiler proofs for root resources and existing objects."""
    import metadata_overlay,object_commit
    from object_lifecycle import bind_root_resource_removals,native_root_feature,root_resource_removals

    if 'Configuration.xml' in snapshot:return None
    root_files={name:row for name,row in snapshot.items() if name==ROOT_RESOURCE_PLAN or name.startswith('Ext/')}
    object_files={name:row for name,row in snapshot.items() if name not in root_files}
    if not root_files or not object_files:return None
    slots=root_resource_inputs(root_files)
    if not slots and root_files.keys()!={ROOT_RESOURCE_PLAN}:return None
    removal_plan=root_resource_requests(root_files,working)
    if any(row['path'] in removal_plan[2] for row in slots.values()):return None
    feature=native_root_feature(context)
    removed=root_resource_removals(context,root_files,working,native_owner_ids={context.root,feature},plan=removal_plan)
    objects=metadata_overlay.bind(request,context,working,object_files,work,working_snapshot=snapshot)
    if objects is None:return None
    if slots:resources=bind(request,context,working,root_files,slots,work,feature,removed)
    else:resources=bind_root_resource_removals(request,context,removed)
    if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
    contents={**resources.contents,**objects.contents}
    records=set(resources.review.get('changed_records',()))
    if not slots:records.update(removed)
    for oid,entry in objects.contents.items():
        if entry.body!=context.image[oid]:records.add(oid)
        records.update(name for name,_ in entry.streams)
    review={**objects.review,**resources.review}
    review.update(has_changes=bool(contents),addressed=True,compiler='ibcmd-addressed-root-resources-and-metadata-overlay',
        changed_records=sorted(records),
        changed_files=sorted(set(resources.review['changed_files'])|set(objects.review['changed_files'])),
        deleted_files=sorted(set(resources.review['deleted_files'])|set(objects.review['deleted_files'])),
        diff=resources.review['diff']+objects.review['diff'])
    bound=BoundChanges(contents,{**resources.after,**objects.after},
        {**resources.source_files,**objects.source_files},{**resources.target_files,**objects.target_files},review)
    return object_commit.finalize_bound(request,context,bound)
