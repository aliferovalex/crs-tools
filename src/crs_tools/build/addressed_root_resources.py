"""Compile whole root resources using an addressed, read-only compiler context."""

from pathlib import Path
import copy

from crs_tools.build import (
    addressed_content,
    addressed_selection,
    ibcmd_backend,
    metadata_overlay,
    partial_structure_preparation as lifecycle,
)
from crs_tools.changes import (
    bootstrap_context,
    external_dependencies,
    module_commit,
    native_content,
    object_changes,
    object_resources,
    partial_dependencies,
    partial_resource_files,
    standalone_exchange,
    xml_compare,
)
from crs_tools.changes.native_content import BoundChanges
from crs_tools.changes.partial_resource_files import (
    ROOT_RESOURCE_PLAN,
    root_resource_inputs,
    root_resource_requests,
)
from crs_tools.exports import export_snapshot, partial_baseline, scoped_cf_export
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import native_streams
from crs_tools.storage.frozen_inputs import frozen_bytes


def root_resource_removals(context,snapshot,working,*,native_owner_ids=(),plan=None):
    root=context.root
    if context.oid!=root:
        raise ValueError('Addressed root resource removal requires the selected configuration root')
    requested=partial_resource_files.root_resource_requests(snapshot,working) if plan is None else plan
    if not requested[2]:return {}
    if not native_owner_ids:
        bindings,_=object_resources.source_map(context,root)
        keys={bindings[name] for name in requested[2] if name in bindings}
        if keys:object_resources.read_source(context,root,keys)
    versions=context.rows[root]['externals']
    owner=dict(context.data['objects'][root],entries=versions.keys())
    entries={key:dict(context.data['entries'][key],version=version,
                status='supported' if context.data['entries'][key]['outputs'] else 'opaque') for key,version in versions.items()}
    data=dict(root_id=root,objects={root:owner},entries=entries,files=context.data['files'])
    return partial_resource_files.root_resource_removals(data,snapshot,working,plan=requested,native_owner_ids=native_owner_ids)[1]


def bind_root_resources(request,context,before,updates,original,target,review,*,native_snapshot):
    """Bind whole-file edits and explicit removals without assembling a packet."""
    if not updates:
        return native_content.BoundChanges({},{},original,target,review)
    root=context.root
    frame=context.frames[root]
    body=before[root]
    after={root:body,**{key:raw for key,raw in updates.items() if raw is not None}}
    links=lifecycle.opaque_root_links(root,frame,native_snapshot,before,after,updates.keys(),request['platform'])
    docs=copy.deepcopy(frame.docs)
    if any(old!=new for old,new in links.values()):
        state=dict(root_id=root,objects=context.rows)
        docs[0][14],_=partial_dependencies.reconcile_opaque_resource_links(context.data,state,context.objects,context.rows,
            root,body,links,None,context.frozen,read_source=context.read,ensure_declaration=context.declaration)
    entry=native_content.compiled_stream_updates(docs,frame.saved,body,root,updates,platform=request['platform'])
    return native_content.BoundChanges({root:entry},after,original,target,review)


def record_root_resource_removals(review,removed,versions):
    if not removed:return
    ordered=sorted(removed.items(),key=lambda item:item[1]['path'])
    paths={row['path']:versions[key] for key,row in ordered}
    review['diff']+=''.join(f'Delete {row["path"]} ({key}, {versions[key]})\n' for key,row in ordered)
    review['deleted_files']=sorted(set(review['deleted_files'])|paths.keys())
    review.update(root_resource_removals=paths,native_root_resource_removal=True)


def bind_root_resource_removals(request,context,removed):
    root=context.root
    review=dict(has_changes=bool(removed),changed_files=[],deleted_files=[],diff='',
                complete_cf_required=False,captured=False,committed=False)
    record_root_resource_removals(review,removed,context.rows[root]['externals'])
    before={root:context.image[root],**context.read(removed)}
    return bind_root_resources(request,context,before,dict.fromkeys(removed),{},{},review,
                               native_snapshot=context.encoded[root])


def remove_opaque_root_resources(request,context,working,snapshot):
    """Bind a standalone removal plan to the native root and its graph."""

    common=addressed_selection.native_root_feature(context)
    removed=root_resource_removals(context,snapshot,working,native_owner_ids={context.root,common})
    bound=bind_root_resource_removals(request,context,removed)
    if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
    return addressed_content.finalize_bound(request,context,bound)


def scoped_files(request,root,members,keys,routes):
    """Decode selected native streams with the compiler's temporary root."""
    if not keys:return {}
    result=scoped_cf_export.selected(Path(request['executable']),request['platform'],members,root,keys,
        dict(collections=[]),{},kind='Configuration',definition='Configuration.xml',
        expected_name='CRSResourceContext',compiler_factory=ibcmd_backend.Compiler,
        exact_streams={key for key in keys if routes[key]['codec']=='Help'})
    del result['Configuration.xml']
    return result


def compile_members(compiler,platform,work,name,files):
    directory=work/name
    export_snapshot.write_files(directory,files,exclusive=True)
    candidate=directory.with_suffix('.cf')
    compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
    records,_=cf_records.record_fingerprints(candidate)
    return cf_records.read_records(candidate,records)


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
    native_only={routes[key]['path']:key for key,raw in updates.items()
                 if raw is not None and routes[key]['path'] in target
                 and not any(object_resources.matches(routes[key],name) for name in changed+deleted)}
    difference=[]
    for name in sorted(set(changed)|set(deleted)):
        left=original.get(name,b'')
        right=target.get(name,b'')
        try:difference.append(object_changes.text_diff(left.decode('utf-8-sig'),right.decode('utf-8-sig'),name))
        except UnicodeDecodeError:difference.append('Binary file '+name+' changed\n')
    difference.extend(object_changes.native_file_note(name,key) for name,key in sorted(native_only.items()))
    return dict(has_changes=bool(updates),changed_files=sorted(set(changed)|native_only.keys()),deleted_files=deleted,diff=''.join(difference),
                compiler='ibcmd-bootstrap-addressed-root-resources',complete_cf_required=False,captured=False,committed=False,
                changed_records=sorted(updates))


def prepare(request,context,working,snapshot,slots,work,removal_plan):

    feature=addressed_selection.native_root_feature(context)
    removed=root_resource_removals(context,snapshot,working,native_owner_ids={context.root,feature},plan=removal_plan)
    bound=bind(request,context,working,snapshot,slots,work,feature,removed)
    if partial_baseline.scan(working)!=snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
    return addressed_content.finalize_bound(request,context,bound)


def read_inputs(context,working,snapshot,slots,feature,removed):
    root=context.root
    versions=context.rows[root]['externals']
    routes={}
    for suffix,rule in slots.items():
        key=feature+suffix
        existing={name for name in versions if name.endswith(suffix)}
        if existing and existing!={key}:
            raise ValueError('Root resource has no unique native slot: '+rule['path'])
        routes[key]=dict(rule,owner_id=root,kind='Configuration')
    target={name:frozen_bytes(working,name,row)
            for name,row in snapshot.items() if name!=ROOT_RESOURCE_PLAN}
    for route in routes.values():
        if route['codec']=='Module':
            raw=target[route['path']]
            module_commit.addressed_text(raw)
    # One root snapshot must prove the old payload of every stream in the final delta.
    old=context.read((routes.keys()&versions.keys())|removed.keys())
    return routes,target,old,context.encoded[root]


def original_dependencies(context,feature,routes,old):
    root=context.root
    editable={key:old[key] for key in routes.keys()&old.keys()}
    assets={identity:dict(kind='Configuration',object_id=root) for identity in (root,feature)}
    refs=external_dependencies.stream_references('Configuration',root,context.image[root],editable,assets)
    features={native.val(value):oid for oid,docs in context.objects.items() for value in docs[0][13][1:]}
    return {value if value in context.objects else features.get(value) for value in refs}-{None,root}


def includes_subsystems(routes):
    return any(row['codec'] in ('StandaloneContent','CommandInterface') for row in routes.values())


def exchange_key(routes):
    return next((key for key,row in routes.items() if row['codec']=='StandaloneContent'),None)


def decode_original(request,context,routes,old,compiler,work,files):
    root=context.root
    editable={key:old[key] for key in routes.keys()&old.keys()}
    if not editable:return {}
    decoder=compile_members(compiler,request['platform'],work,'root-resource-decoder',files)
    versions=context.rows[root]['externals']
    original=scoped_files(request,root,source_members(decoder,editable,versions),editable.keys(),routes)
    exchange=exchange_key(routes)
    if exchange in editable:
        path=standalone_exchange.PATH
        original[path],_,_=standalone_exchange.incoming_file(context.data,exchange,original[path],old[exchange],
            context.image[root],request['platform'])
    return original


def target_files(data,source_data,routes,target,old,original):
    clearing=object_resources.clear_intents(dict(routes=routes),target)
    if any(routes[key]['files']!={routes[key]['path']} for key in clearing):
        raise ValueError('Empty root resource has supplied companion files')
    cleared_paths={routes[key]['path'] for key in clearing}
    inputs={name:raw for name,raw in target.items() if name not in cleared_paths}
    expected=dict(target)
    proof=None
    exchange=exchange_key(routes)
    if exchange is not None:
        path=standalone_exchange.PATH
        proof=standalone_exchange.plan(data,exchange,target[path],old.get(exchange),original.get(path),source_data=source_data)
        if exchange not in clearing:
            inputs[path]=standalone_exchange.project(target[path],proof)
            expected[path]=inputs[path]
    return inputs,expected,clearing,proof


def verify_delta(request,context,routes,old,target,original,compiled,clearing,expected,proof,removed):

    exchange=exchange_key(routes)
    if proof is not None and exchange not in clearing:
        if exchange not in compiled:raise ValueError('Compiler omitted the submitted standalone content stream')
        if proof.get('retained'):compiled[exchange]=old[exchange]
        else:compiled[exchange]=standalone_exchange.install(compiled[exchange],proof)
        standalone_exchange.verify(compiled[exchange],proof)
    rendered=scoped_files(request,context.root,compiled,routes.keys()&compiled.keys(),routes)
    bindings={name:dict(owner_id=context.root,streams=[key]) for key,row in routes.items() for name in row['files']}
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
            same_files=files=={name for name in original if object_resources.matches(row,name)} and all(
                xml_compare.file_equal(name,target[name],original[name]) for name in files)
            if same_files and previous is not None and new is not None:
                role=native_streams.CODEC_ROLES.get(row['codec'])
                if role not in native_streams.STRUCTURED_ROLES or (
                        external_dependencies.direct_resource_references(role,previous)
                        ==external_dependencies.direct_resource_references(role,new)):
                    continue
            if (row['codec']=='StandaloneContent' and previous is not None and new is not None
                    and standalone_exchange.contents(previous)==standalone_exchange.contents(new)):continue
            if previous is None and object_resources.empty_file(row,target[row['path']]):continue
            if previous is not None and new is None:
                raise ValueError('Compiler omitted an existing root resource slot: '+row['path'])
        if new!=previous:updates[key]=new
    review=local_review(original,target,updates,{**routes,**removed})
    record_root_resource_removals(review,removed,context.rows[context.root]['externals'])
    if exchange in updates:review['standalone_exchange']=proof
    return updates,review


def bind(request,context,working,snapshot,slots,work,feature,removed):

    root=context.root
    body=context.image[root]
    routes,target,old,native_snapshot=read_inputs(context,working,snapshot,slots,feature,removed)
    virtual,inputs=bootstrap_context.root_context_inputs(context.data,body,request['platform'],target,with_dependencies=True)
    selection=addressed_selection.Selection(context,dict(data=virtual,plan=dict(new_ids=[],object_ids=[]),files=inputs),
        context_root=True,project_subsystems=includes_subsystems(routes))
    for oid in sorted(original_dependencies(context,feature,routes,old)):selection.include(oid,'original root resource')
    exchange=exchange_key(routes)
    if exchange is not None:
        _,_,selector,_=standalone_exchange.settings(target[standalone_exchange.PATH])
        if selector is not None and (selector.text or '').strip():
            selection.include(standalone_exchange.selector_id(context.data,selector.text.strip()),'target standalone exchange plan')
    selection.closure()
    planned=selection.files()
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                 compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options,base_free=True) as compiler:
        planned={name:raw for name,raw in planned.items() if name not in target}
        original=decode_original(request,context,routes,old,compiler,work,planned)
        inputs,expected,clearing,proof=target_files(context.data,context.data,routes,target,old,original)
        compiled=compile_members(compiler,request['platform'],work,'root-resource-target',{**planned,**inputs})
        updates,review=verify_delta(request,context,routes,old,target,original,compiled,clearing,expected,proof,removed)
    return bind_root_resources(request,context,{root:body,**old},updates,original,target,review,
                               native_snapshot=native_snapshot)


class CombinedChanges:
    """Whole root streams that share a projected lifecycle compiler."""
    def __init__(self,request,context,working,snapshot,*,removal_plan=None):

        self.request,self.context=request,context
        self.slots=root_resource_inputs(snapshot)
        if not self.slots and snapshot.keys()!={ROOT_RESOURCE_PLAN}:
            raise ValueError('Submit whole supported root resource bundles')
        if removal_plan is None:removal_plan=root_resource_requests(snapshot,working)
        competing={row['path'] for row in self.slots.values()}&removal_plan[2].keys()
        if competing:raise ValueError('Root resource has competing local changes: '+', '.join(sorted(competing)))
        self.feature=addressed_selection.native_root_feature(context)
        self.removed=root_resource_removals(context,snapshot,working,
            native_owner_ids={context.root,self.feature},plan=removal_plan)
        self.routes,self.submitted,self.old,self.native_snapshot=read_inputs(
            context,working,snapshot,self.slots,self.feature,self.removed)

    def compiler_inputs(self,data,work):

        request,context=self.request,self.context
        self.original={}
        if self.routes.keys()&self.old.keys():
            body=context.image[context.root]
            virtual,inputs=bootstrap_context.root_context_inputs(context.data,body,request['platform'],{},with_dependencies=True)
            selection=addressed_selection.Selection(context,dict(data=virtual,plan=dict(new_ids=[],object_ids=[]),files=inputs),
                context_root=True,project_subsystems=includes_subsystems(self.routes))
            for oid in sorted(original_dependencies(context,self.feature,self.routes,self.old)):
                selection.include(oid,'original root resource')
            selection.closure()
            options=dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                         compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
            with ibcmd_backend.Compiler(options,base_free=True) as compiler:
                self.original=decode_original(request,context,self.routes,self.old,compiler,work,selection.files())
        inputs,self.expected,self.clearing,self.proof=target_files(
            data,context.data,self.routes,self.submitted,self.old,self.original)
        return inputs

    def include_dependencies(self,selection,data):
        if exchange_key(self.routes) is None:return
        _,_,selector,_=standalone_exchange.settings(self.submitted[standalone_exchange.PATH])
        if selector is not None and (selector.text or '').strip():
            selection.include(standalone_exchange.selector_id(data,selector.text.strip()),'target standalone exchange plan')

    def verify(self,candidate,names):
        compiled=cf_records.read_records(candidate,names) if self.routes else {}
        return verify_delta(self.request,self.context,self.routes,self.old,self.submitted,self.original,
            compiled,self.clearing,self.expected,self.proof,self.removed)


def prepare_with_objects(request,context,working,snapshot,work):
    """Join independent compiler proofs for root resources and existing objects."""

    if 'Configuration.xml' in snapshot:return None
    root_files={name:row for name,row in snapshot.items() if name==ROOT_RESOURCE_PLAN or name.startswith('Ext/')}
    object_files={name:row for name,row in snapshot.items() if name not in root_files}
    if not root_files or not object_files:return None
    slots=root_resource_inputs(root_files)
    if not slots and root_files.keys()!={ROOT_RESOURCE_PLAN}:return None
    removal_plan=root_resource_requests(root_files,working)
    if any(row['path'] in removal_plan[2] for row in slots.values()):return None
    feature=addressed_selection.native_root_feature(context)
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
    return addressed_content.finalize_bound(request,context,bound)
