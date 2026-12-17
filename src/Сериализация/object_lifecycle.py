"""Stored lifecycle preparation from addressed snapshots and whole parent XML.

Collection planning, application compilation and graph allocation are shared
with partial preparation. No complete source CF or synthetic application data.
"""
from frozen_inputs import frozen_bytes
import base64,copy,json,tempfile,uuid
from pathlib import Path

import bootstrap_context,compiled_graph,cf_records, ibcmd_backend,metadata_context,metadata_identifiers,metadata_structure
import addressed_exchange_content
import calculation_link_retention
import calculation_register_search
import common_attribute_context,common_attribute_references
import configuration_export as export
import native_configuration_reader,native_content,native_metadata as native,native_streams
import object_bootstrap,object_changes,object_xml_changes
import partial_baseline as partial,partial_structure,partial_structure_preparation as lifecycle,partial_compilation
import partial_dependencies,partial_form_files,partial_resource_files
import repository_cache,resource_limits as limits,xml_compare,xml_namespaces
import object_resources
import predefined_rebinding
import native_collections
import root_registration_edits
import standalone_exchange


class Selection(bootstrap_context.Selection):
    def __init__(self,context,structure,*,preserve_children=(),preserve_classes=None,
                 context_root=False,project_subsystems=False,exchange_participants=None,compiler_declarations=None,
                 supplied_functions=None):
        self.context=context;self.new=set(structure['plan']['new_ids'])
        self.context_root=context_root
        self.retained=structure['plan'].get('opaque_relocations',{})
        self.selector_owners={}
        self.form_targets={}
        self.input_types={}
        self.unavailable_types=set()
        self.exchange_participants=exchange_participants
        selected=set(structure['plan']['object_ids'])
        if context_root:selected.discard(context.root)
        self.external_functions = unchanged_external_functions(context, structure, selected - self.new)
        self.supplied_functions = supplied_functions or {}
        references=common_attribute_context.AddressedResolver(structure['data'],context,selected)
        files=references.bind_submitted(selected,structure['files'])
        super().__init__(structure['data'],context.frozen,selected,files,
            preserve_children=preserve_children,preserve_classes=preserve_classes,
            carried_collections=structure['plan'].get('carried_collections'),
            project_subsystems=project_subsystems or 'standalone_exchange' in structure['plan'],common_references=references,
            read_body=lambda oid:context.read({oid})[oid],platform=context.request['platform'],
            available_files=compiler_declarations)
        import native_input_context
        self.submitted=dict(self.submitted)
        for key in selected:
            path=self.data['objects'][key]['definition']['path']
            if path in self.submitted:
                self.submitted[path]=native_input_context.addressed(self,path,self.submitted[path])
        bootstrap_context.verify_preserved(self)

    def include(self,key,reason):
        if key in self.retained:
            definition=self.data['objects'][key]['definition']
            path=definition['path'] if definition else key
            raise ValueError('Materialize the whole relocated compiler dependency: '+path)
        super().include(key,reason)

    def declaration(self, key):
        raw = super().declaration(key)
        if key in self.external_functions or key in self.supplied_functions:
            return bootstrap_context.without_external_functions(raw)
        return raw

    def text(self,key):
        """Read real declarations without pulling unselected form resources."""
        if key not in self.new and not (self.context_root and key==self.root):
            name=self.context.data['objects'][key]['definition']['path']
            if name in self.available_files:return super().text(key)
            participants=self.exchange_participants
            temporary=participants.declarations.get(key) if participants else None
            if temporary is None:
                try:self.context.declaration(key)
                except object_xml_changes.ExportUnavailable:
                    temporary=participants.declaration(key) if participants else None
                    if temporary is None:raise
            if temporary is None:self.data['files'].setdefault(name,self.context.data['files'][name])
            else:self.available_files[name]=temporary
        return super().text(key)

    def scan_file(self,name,raw,reason):
        if not name.endswith('/Ext/Form.xml'):
            return super().scan_file(name,raw,reason)
        import native_input_context

        projected=native_input_context.addressed(self,name,raw)
        super().scan_file(name,projected,reason)
        if projected!=raw:self.projected_forms.setdefault(name,projected)

    def closure(self):
        used=super().closure()
        if self.exchange_participants:self.exchange_participants.verify_usage(used,self.reasons)
        return used

    def resource(self,key,codec):
        if key in self.new:raise ValueError('New lifecycle resource must be supplied as a whole file')
        self.context.resources(key,codec=codec)
        self.data['files'].update(self.context.data['files'])
        for name,row in self.context.data['entries'].items():
            if row['owner_id']==key:self.data['entries'][name]=row
        return super().resource(key,codec)


def unchanged_external_functions(context, structure, selected):
    """Only a whole, independently read source declaration can authorize pruning."""
    retained = {}
    moved = structure['plan'].get('relocated_objects', {})
    for key in selected - moved.keys():
        definition = context.data['objects'][key]['definition']
        if definition is None or definition['kind'] != 'ExternalDataSource':
            continue
        path = definition['path']
        if path not in structure['files']:
            continue
        original = frozen_bytes(context.frozen, path, context.data['files'][path])
        functions = bootstrap_context.unchanged_external_functions(original, structure['files'][path], key)
        if not functions:
            continue
        if not {identity for identity, _ in functions} <= native_streams.identities(context.objects[key][0]):
            raise ValueError('External data source functions are absent from its native descriptor')
        retained[key] = functions
    return retained


def changed_external_functions(context, structure):
    selected={}
    for oid in structure['plan']['object_ids']:
        definition=structure['data']['objects'][oid]['definition']
        if definition is None or definition['kind']!='ExternalDataSource':continue
        path=definition['path']
        if path not in structure['files']:continue
        before=None
        if oid in context.rows:
            original=context.data['objects'][oid]['definition']['path']
            before=frozen_bytes(context.frozen,original,context.data['files'][original])
        if members:=bootstrap_context.changed_external_function_members(before,structure['files'][path],oid):
            selected[oid]=members
    return selected


def compilation_selection(context,structure,*,native_root=False,**options):
    if native_root:
        args=(structure['data'],context.image[context.root],context.request['platform'],structure['files'])
        plan=structure['plan']
        if root_registration_edits.has_edits(plan):
            roles=plan.get('root_default_roles')
            inherited=roles if roles and not roles.get('explicit') else None
            data,files=root_registration_edits.compiler_inputs(*args,plan['root_registrations'],default_roles=inherited)
        else:data,files=bootstrap_context.root_context_inputs(*args,with_dependencies=True)
        structure=dict(structure,data=data,files=files)
    return Selection(context,structure,context_root=native_root,**options)


def dependent_named_resources(context,replacements,excluded,snapshot):
    """Load whole resources whose named style or subprocess target is replaced."""
    styles={old:pair for old,pair in replacements.items() if pair[1].startswith('StyleItem.')}
    processes={old:pair for old,pair in replacements.items() if pair[1].startswith('BusinessProcess.')}
    graphical=styles|processes
    if not graphical:return {},{}
    import native_resource_references

    kinds={'Style':'Style','CommonTemplate':'Template','Template':'Template','BusinessProcess':'Flowchart'}
    routes={metadata_structure.profile(kind)['class_id']:
            (kind,codec,next(suffix for suffix,route in native_streams.routes(kind).items() if route['codec']==codec))
            for kind,codec in kinds.items()}
    template_roles=dict(partial_resource_files.TEMPLATE_RETARGET_ROLES.values())
    classes=metadata_identifiers.class_labels()
    proofs,files={},{}
    for oid in sorted(context.objects.keys()-excluded):
        body=context.objects[oid][0]
        linked=graphical.keys() & native.metadata_relations(body[14]).keys()
        if not linked:
            continue
        cls=native.val(body[2])
        if cls in routes:
            kind,codec,suffix=routes[cls]
        elif classes.get(cls,'').endswith('Form'):
            kind,codec=classes[cls],'ManagedForm'
            suffix,=(suffix for suffix,route in native_streams.routes(kind).items() if route['codec']==codec)
        else:
            continue
        key=oid+suffix
        if key not in context.rows[oid]['externals']:continue
        if codec=='Template':
            role=template_roles.get(native_streams.template_content_code(kind,context.read({oid})[oid]))
            if role is None:continue
        else:role=native_streams.CODEC_ROLES[codec]
        choices=graphical if role in ('flowchart','graphical-template') else styles
        if not linked & choices.keys():continue
        paths,_=object_resources.source_map(context,oid)
        path,=(path for path,stream in paths.items() if stream==key and path.endswith('.xml'))
        if path in snapshot:continue
        source=context.read({key})[key]
        if role=='style' and not native_resource_references.style(source) & styles.keys():continue
        object_resources.read_source(context,oid,{key})
        outputs=set(context.data['entries'][key]['outputs'])
        if path not in outputs or any(context.data['files'][name]['owner_ids'] != [oid] for name in outputs):
            raise ValueError('Addressed dependent resource has an unverified owner: '+path)
        raw=frozen_bytes(context.frozen,path,context.data['files'][path])
        proof=partial_resource_files.resource_retarget_proof(role,path,raw,choices,lambda:source)
        if proof:
            proofs[key]=dict(proof,owner_id=oid)
            files[path]=oid,raw
            for name in outputs-{path}-snapshot.keys():
                files[name]=oid,frozen_bytes(context.frozen,name,context.data['files'][name])
    return proofs,files


def dependent_declarations(context,structure,snapshot):
    """Freeze unchanged XML whose typed references bind to replacement identities."""
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def prior(oid):
        context.declaration(oid)
        return lifecycle.record(context.data,oid,context.frozen)

    plan=structure['plan']
    targets=structure['records']
    source=context.data['objects']
    removed=set(plan['removed_ids'])
    old_paths={source[oid]['definition']['path']:oid for oid in removed if source[oid]['definition'] is not None}
    stored=partial_structure.branch_target_replacements(
        context.data,structure['data']['objects'],old_paths,plan['new_ids'])
    surviving={oid:row for oid,row in targets.items()
        if oid in source and oid not in removed and source[oid]['definition'] is not None}
    inline=partial_structure.inline_target_replacements(context.data,surviving,prior)
    if not (stored or inline):
        return {},{},{},{},{}
    replacements=partial_structure.replacement_references(stored,inline,prior,targets)
    aliases=partial_structure.replacement_type_aliases(stored,inline,prior,targets)
    replaced_types={old for old,_ in aliases.values()}
    needles={value.encode('ascii') for value in replacements.keys()|replaced_types}
    providers={owner for _,_,owner in inline.values()}|replacements.keys()|replaced_types
    excluded=targets.keys()|removed|set(plan.get('relocated_objects',{}))
    candidates={oid for oid,docs in context.objects.items() if oid not in excluded
        and context.data['objects'][oid]['definition'] is not None
        and providers & native.metadata_relations(docs[0][14]).keys()}
    files,content,types={},{},{}
    for oid,body in context.iter_bodies(candidates):
        kind=source[oid]['definition']['kind']
        old_links,old_types,handler,picture=partial_structure.stationary_native_references(body,needles,replacements,replaced_types,kind=kind)
        if not (old_links or old_types or picture):
            continue
        try:
            context.declaration(oid)
        except object_xml_changes.ExportUnavailable:
            continue
        name=context.data['objects'][oid]['definition']['path']
        raw=frozen_bytes(context.frozen,name,context.data['files'][name])
        bound,type_bound=partial_structure.stationary_xml_references(raw,old_links,old_types,replacements,aliases,
                                                                    handler=handler,picture=picture,kind=kind)
        if bound:content[oid]=bound
        if type_bound:types[oid]=type_bound
        if bound or type_bound:files[name]=raw
    streams,resources=dependent_named_resources(context,replacements,removed|set(plan.get('relocated_objects',{})),snapshot)
    for row in streams.values():
        name=source[row['owner_id']]['definition']['path']
        files[name]=frozen_bytes(context.frozen,name,context.data['files'][name])
    return files,content,types,streams,resources


def target_sources(objects,image):
    def guid(value):
        try:return str(uuid.UUID(native.val(value)))
        except ValueError:
            raw=base64.b64decode(native.val(value),validate=True)
            if len(raw)!=20:raise ValueError('Invalid compiled preview version reference')
            return str(uuid.UUID(bytes_le=raw[:16]))
    versions={key:dict(local=guid(docs[0][8]),externals={native.val(name):guid(value) for name,value in zip(docs[0][11][1::2],docs[0][11][2::2])}) for key,docs in objects.items()}
    return dict(snapshots=[],descriptions={},_native_input=dict(objects=objects,image=image,versions=versions))


def standalone_plan(context,structure,resources):
    name=standalone_exchange.PATH
    if name not in structure['files']:return None
    key,=(key for key in resources['whole'] if resources['routes'][key]['codec']=='StandaloneContent')
    old=context.image[key] if key in context.data['entries'] else None
    previous=(context.frozen/name).read_bytes() if name in context.data['files'] else None
    return standalone_exchange.plan(structure['data'],key,structure['files'][name],old,previous,source_data=context.data)


def install_standalone(candidate,names,proof,source):
    key=proof['key']
    if key not in names:raise ValueError('Compiler omitted the submitted standalone content stream')
    compiled=cf_records.read_records(candidate,{key})[key]
    final=standalone_exchange.install(compiled,proof)
    old=source.get(key)
    if old is not None and standalone_exchange.contents(old)==standalone_exchange.contents(final):final=old
    standalone_exchange.verify(final,proof)
    if final==compiled:return candidate
    installed=candidate.with_name('compiled-standalone.cf')
    cf_records.replace_records(candidate,installed,{key:final},expected_source=names)
    return installed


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


def native_root_feature(context):
    root=context.root
    frame=context.frames[root]
    tree=native.Parser(context.image[root].decode('utf-8-sig')).documents()
    identities=native_configuration_reader.contained_objects(tree,root,context.request['platform'])
    common=identities[native_configuration_reader.ROOT_FEATURE_CLASS]
    if native.val(frame.metadata[2])!=native_configuration_reader.ROOT_CLASS or common not in native_streams.identities(frame.metadata):
        raise ValueError('Invalid resource owner for opaque configuration root')
    return common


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
    import object_commit

    common=native_root_feature(context)
    removed=root_resource_removals(context,snapshot,working,native_owner_ids={context.root,common})
    bound=bind_root_resource_removals(request,context,removed)
    if partial.scan(working)!=snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
    return object_commit.finalize_bound(request,context,bound)


def reordered_owners(context,structure,resources,changed_resources):
    """Identify owners with only a local permutation of stored child UUIDs."""
    plan=structure['plan'];files=structure['files'];orders={}
    candidates=set(plan['owner_ids'])-set(plan.get('relocated_objects',{}))
    candidates.difference_update(structure['data']['objects'][key]['parent_id'] for key in plan['new_ids'])
    candidates.difference_update(context.rows[key]['parent_id'] for key in plan['removed_ids'])
    if plan.get('standalone_exchange') or root_registration_edits.has_edits(plan):candidates.discard(context.root)
    if not candidates:return orders
    for key in changed_resources | resources['retired'].keys():
        route=resources['routes'].get(key) or context.data['entries'][key]
        candidates.discard(route['owner_id'])
    for oid in candidates:
        definition=context.data['objects'][oid]['definition'];path=definition['path']
        if path not in files:continue
        classes={xml_compare.Q+row['xml_name']:row['item_class_id']
            for row in metadata_structure.profile(definition['kind'])['collections']
            if row['storage']=='stored_name' and row.get('item_class_id')}
        sequences=xml_compare.stored_reorders(path,(context.frozen/path).read_bytes(),files[path],classes)
        if not sequences:continue
        children={(cls,native.val(context.objects[key][0][9])):key
            for key,cls in metadata_context.children(context.objects[oid][0])}
        if any((classes[tag],name) not in children for tag,(old,_) in sequences.items() for name in old):
            raise ValueError('Stored reorder names differ from coherent child ownership')
        orders[oid]={classes[tag]:[[children[classes[tag],name] for name in names] for names in pair]
            for tag,pair in sequences.items()}
    return orders


def dependent_reorders(context,reorders,source_records,target_records,resources,files,removed):
    """Keep ordinary compilation when a mixed operation must rebind this body."""
    entries=context.data['entries']
    identities=object_resources.rebinding_identities(source_records,target_records,removed)
    affected=set(object_resources.retargeted_metadata(source_records,target_records,reorders,
        context.read,identities=identities))
    streams=object_resources.retargeted(source_records,target_records,entries,resources['whole'],
        context.read,identities=identities)
    if identities:
        affected.update(key for key in reorders if identities & native.metadata_relations(context.objects[key][0][14]).keys())
    values=predefined_rebinding.proof(source_records,target_records,entries,files,reorders,context.read,
                                     platform=context.request['platform'])
    affected.update(values.get('bodies',{}))
    affected.update(entries[key]['owner_id'] for key in set(streams)|values.get('streams',{}).keys())
    return affected & reorders.keys()


def stage_module_removals(context, input_directory, snapshot, definitions, removals, work):
    """Supply verified declarations and review files for native module removals."""
    from object_commit import describe_module_removal

    working = input_directory
    owners = {proof['owner_id'] for proof in removals.values()}
    carried = {}
    for owner in sorted(owners-definitions.keys()):
        context.declaration(owner)
        definition = context.data['objects'][owner]['definition']
        path = definition['path']
        if path in snapshot:
            raise ValueError('Module removal owner declaration conflicts with the submitted path: '+path)
        definitions[owner] = dict(id=owner, **definition, node=partial.metadata(context.frozen/path,owner))
        carried[path] = context.data['files'][path]
    if carried:
        working = work/'module-removal-input'
        partial.copy_files(input_directory,working,snapshot)
        partial.copy_files(context.frozen,working,carried)
        snapshot = {**snapshot, **carried}
    notes = []
    sources = context.read(removals)
    for key, proof in removals.items():
        source, note = describe_module_removal(key,proof,sources[key])
        notes.append(note)
        if source is not None:
            path = proof['path']
            context.store(proof['owner_id'],{path:source},{path:key})
    return working, snapshot, ''.join(notes)


def resource_declarations(context,definitions,snapshot,platform):
    """Resolve omitted owners from pinned declarations, not from filenames alone."""
    import object_commit

    owners,modules=object_resources.omitted_declarations(context,snapshot)
    if not owners:return {}
    missing=set(owners.values())-definitions.keys()
    paths={name for name,path in modules.items() if owners.get(path) in missing}
    selected=set()
    if paths:
        bindings=object_commit.bind_module_paths(context,paths,platform,require_selected=False)
        selected.update(owner for owner,_,_ in bindings.values())
    for oid in sorted(missing):
        context.declaration(oid)
    records=partial_resource_files.frozen_declarations(context.data,context.frozen,missing)
    available=object_resources.routes(records,standalone=True)
    selected.update(row['owner_id'] for row in available.values() if row['path'] in snapshot)
    return {oid:records[oid] for oid in sorted(selected)}


def reviewed_module_plan(context, reviewed):
    """Convert Git deletions to the same pinned stream versions as an explicit plan."""
    import module_commit
    import object_commit

    bindings = object_commit.bind_module_paths(context, reviewed, context.request['platform'], require_selected=False)
    versions = {}
    for path, (owner, key, embedded) in bindings.items():
        if embedded or key not in context.rows[owner]['externals']:
            raise ValueError('Missing standalone module registration: '+path)
        versions[path] = context.rows[owner]['externals'][key]
    streams = context.read(key for _, key, _ in bindings.values())
    for path, (_, key, _) in bindings.items():
        source = module_commit.source_text(streams[key]).encode('utf-8')
        if not xml_compare.file_equal(path, source, reviewed[path]):
            raise ValueError('Reviewed module differs from native source: '+path)
    return dict(schema=1,remove=versions)


def prepare(request,*,fetcher=None):
    import external_native_donor
    import object_commit
    compact_root='inventory' in request['sources']
    if not compact_root and not request['sources'].get('context'):
        raise object_bootstrap.ContextRequired('Stored lifecycle requires coherent metadata context')
    input_directory=Path(request['directory']);working=input_directory
    working_snapshot=partial.scan(input_directory);snapshot=working_snapshot;oid=request['object_id']
    donor=Path(request['form_cf']).resolve() if request.get('form_cf') else None
    resource_donor=Path(request['resource_cf']).resolve() if request.get('resource_cf') else None
    donor_stamp=partial_compilation.stamp(donor) if donor is not None else None
    resource_stamp=partial_compilation.stamp(resource_donor) if resource_donor is not None else None
    if donor is not None and not any(name.endswith('/Ext/Form.xml') for name in snapshot):
        raise ValueError('Addressed form_cf requires a managed form with its whole layout')
    if resource_donor is not None and not any(name.endswith(('/Ext/Predefined.xml','/Ext/AdditionalIndexes.xml')) or
            name.startswith('ExternalDataSources/') and name.count('/')==1 and name.endswith('.xml')
            or external_native_donor.declaration_path(name) for name in snapshot):
        raise ValueError('Addressed resource_cf requires a whole resource or external declaration')
    historical_removals=request.get('_historical_resource_removals',{})
    with tempfile.TemporaryDirectory(prefix='crs-object-lifecycle-') as temporary:
        work=Path(temporary);context=object_bootstrap.Context(request,oid,None,None,work/'source',fetcher)
        control=partial_resource_files.ROOT_RESOURCE_PLAN
        collection_file=root_registration_edits.PLAN_FILE
        collection_input=collection_file in snapshot
        root_edit=None
        root_assets=None
        root_plan=None
        removed_modules={}
        context.load(oid)
        # Verify the caller's selected expected version and descriptor against
        # the actual snapshot, even when none of its old streams are needed.
        object_commit.source(dict(request,sources=context.sources()),complete=False)
        if reviewed := request.get('_reviewed_module_sources'):
            if historical_removals or control in snapshot:
                raise ValueError('Conflicting module removal instructions')
            plan=reviewed_module_plan(context,reviewed)
            working=work/'reviewed-modules'
            working.mkdir()
            partial.copy_files(input_directory,working,snapshot)
            partial.json_file(working/control,plan)
            input_directory=working
            working_snapshot=snapshot=partial.scan(working)
        if not historical_removals:
            raw,removals=partial_resource_files.resource_removal_requests(snapshot,working)
            if (oid!=context.root and donor is None and resource_donor is None
                    and control not in snapshot and not collection_input):
                import addressed_extension_resources

                group=addressed_extension_resources.prepare(request,context,working,snapshot,work)
                if group is not None:return group
            module_paths=snapshot.keys()-{control}
            if not collection_input and native_streams.standalone_module_group(module_paths|removals.keys()):
                return object_commit.prepare_module_group(request,context,working,snapshot,module_paths,work,removals)
            module_removals=removals
            if not native_streams.standalone_module_group(removals):
                module_removals=partial_resource_files.nonroot_module_requests(removals)
                if module_removals:
                    root_plan=partial_resource_files.root_resource_plan(raw,
                        {name:version for name,version in removals.items() if name not in module_removals})
            if module_removals:
                bindings=object_commit.bind_module_paths(context,module_removals,request['platform'],require_selected=False)
                removed_modules=object_commit.bind_module_removals(context,bindings,module_paths,module_removals)
                if root_plan is None:
                    snapshot={name:row for name,row in snapshot.items() if name!=control}
        competing=set()
        if collection_input and oid!=context.root:
            raise ValueError('Addressed root registrations require the selected configuration root')
        if root_plan is not None and oid!=context.root:
            raise ValueError('Addressed root resource removal requires the selected configuration root')
        native_root_lifecycle=collection_input or (root_plan is not None and 'Configuration.xml' not in snapshot)
        if donor is None and resource_donor is None and oid==context.root and not collection_input and root_plan is None:
            import addressed_root_resources

            routes=partial_resource_files.root_resource_inputs(snapshot)
            if routes:
                removal_plan=partial_resource_files.root_resource_requests(snapshot,working)
                competing={route['path'] for route in routes.values()}&removal_plan[2].keys()
                if not competing:
                    return addressed_root_resources.prepare(request,context,working,snapshot,routes,work,removal_plan)
            if not routes and any(name==control or name.startswith('Ext/') for name in snapshot):
                combined=addressed_root_resources.prepare_with_objects(request,context,working,snapshot,work)
                if combined is not None:return combined
        if not native_root_lifecycle:
            try:context.declaration(oid)
            except object_xml_changes.ExportUnavailable as error:
                if competing:raise ValueError('Root resource has competing local changes: '+', '.join(sorted(competing))) from error
                route=addressed_exchange_content.native_owner_route(context,snapshot)
                if route is not None:
                    return addressed_exchange_content.prepare_native_owner(request,context,working,snapshot,work,route)
                if oid!=context.root or snapshot.keys()!={control}:raise
                return remove_opaque_root_resources(request,context,working,snapshot)
        else:
            context.data['objects'][oid]['definition']=None
            if collection_input:
                if 'Configuration.xml' in snapshot:
                    raise ValueError('Submit either the native root registration plan or Configuration.xml')
                raw=frozen_bytes(working,collection_file,snapshot[collection_file])
                root_edit=root_registration_edits.read_body(context.data,context.image[oid],request['platform'],raw)
                snapshot={name:row for name,row in snapshot.items() if name!=collection_file}
            if root_edit is None and not snapshot and not removed_modules:
                if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
                return dict(has_changes=False,source_files={},target_files={},review=dict(has_changes=False,changed_files=[],
                    deleted_files=[],diff='',complete_cf_required=False,captured=False,committed=False))
            root_files={name:row for name,row in snapshot.items() if name==control or name.startswith('Ext/')}
            if root_files:
                import addressed_root_resources

                root_assets=addressed_root_resources.CombinedChanges(
                    request,context,working,root_files,removal_plan=root_plan)
                snapshot={name:row for name,row in snapshot.items() if name not in root_files}
                if not snapshot and root_edit is None and not removed_modules:
                    if root_assets.slots:
                        bound=addressed_root_resources.bind(request,context,working,root_files,root_assets.slots,
                            work,root_assets.feature,root_assets.removed)
                    else:bound=bind_root_resource_removals(request,context,root_assets.removed)
                    if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
                    return object_commit.finalize_bound(request,context,bound)
        import metadata_overlay
        root_removed={}
        if control in snapshot:
            root_removed=root_resource_removals(context,snapshot,working,plan=root_plan)
            excluded={control}|{name for key in root_removed for name in context.data['entries'][key]['outputs']}
            snapshot={name:row for name,row in snapshot.items() if name not in excluded}
            if 'Configuration.xml' not in snapshot:
                working=work/'root-removal-input'
                partial.copy_files(input_directory,working,snapshot)
                declaration={'Configuration.xml':context.data['files']['Configuration.xml']}
                partial.copy_files(context.frozen,working,declaration)
                snapshot.update(declaration)
        elif not collection_input and not historical_removals and not removed_modules:
            frozen=object_resources.standalone_declaration(context,oid,snapshot)
            if frozen:
                working=work/'resource-input'
                partial.copy_files(input_directory,working,snapshot)
                partial.copy_files(context.frozen,working,frozen)
                snapshot=partial.scan(working)
            bound=metadata_overlay.bind(request,context,working,snapshot,work,required_owner=oid) if donor is None and resource_donor is None else None
            if bound is not None:
                if frozen and partial.scan(input_directory)!=working_snapshot:
                    raise ValueError('Addressed lifecycle inputs changed during preparation')
                return object_commit.finalize_bound(request,context,bound)
        existing={oid};definitions={}
        for name in snapshot:
            if not xml_compare.xml_source_file(name):continue
            raw=(working/name).read_bytes();xml_compare.document(raw.decode('utf-8-sig'))
            root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
            if root.tag==partial.export.Q+'MetaDataObject' and len(root)==1 and root[0].get('uuid') in context.objects:
                key=root[0].get('uuid');existing.add(key)
                definitions[key]=dict(id=key,kind=root[0].tag.removeprefix(partial.export.Q),path=name,node=root[0])
        companions=resource_declarations(context,definitions,snapshot,request['platform'])
        companion_owners=set(companions)
        definitions.update(companions)
        existing.update(companions)
        companion_declarations={}
        for definition in companions.values():
            name=definition['path']
            companion_declarations[name]=frozen_bytes(context.frozen,name,context.data['files'][name])
        removal_diff=''
        if removed_modules:
            working,snapshot,removal_diff=stage_module_removals(context,working,snapshot,definitions,removed_modules,work)
            existing.update(definitions)
        for owner in existing:
            if owner!=context.root or not native_root_lifecycle:context.declaration(owner)
        # Optional old assets must be accounted for by their native owner;
        # unmentioned resources remain version references, never deletions.
        resources=object_resources.plan(context,definitions,snapshot)
        resources['retired'].update(root_removed)
        for key,proof in removed_modules.items():
            prior=resources['prior_routes'].get(key)
            if (prior is None or prior['codec']!='Module' or prior['path']!=proof['path'] or prior['owner_id']!=proof['owner_id']):
                raise ValueError('Module removal differs from the verified owner declaration: '+proof['path'])
            if key in resources['requested']:
                raise ValueError('Module removal has a competing BSL file: '+proof['path'])
            resources['retired'][key]=dict(prior,reason='explicit-module-removal')
        object_resources.retire_verified_resources(context,definitions,snapshot,resources,historical_removals)
        unavailable_sources={}
        for owner in existing:
            keys={key for key in resources['requested'] if key in context.rows[owner]['externals']}
            if keys:unavailable_sources.update(object_resources.read_replacement_sources(context,owner,keys,resources))
        # A whole layout supplied with a donor binds omitted BSL to an empty module.
        retained_modules=object_resources.retained_form_modules(
            context, resources, snapshot, removed=request.get('_historical_removed_files', ())) if donor is None else {}
        replaced=object_resources.replaced_files(context,resources,definitions)-retained_modules.keys()
        replaced.update(name for key in resources['retired'] for name in context.data['entries'][key]['outputs'])
        retired_files=object_resources.verify_retired_files(context.data,resources,context.frozen,working,snapshot)
        retired_files.update(object_resources.replaced_representation_files(context.data,resources,resources['replacements'],context.frozen,working,snapshot))
        resource_moves=object_resources.relocated_files(context.data,resources)
        discovery=dict(include_content=True,resource_files=resources['files'],
            replaced_files=replaced,excluded_files=retired_files,renamed_files=resource_moves,
            reoccupied=object_resources.reoccupied_outputs(context.data,resources),
            root_edit=root_edit,platform=request['platform'],read_source=context.read)
        structure=partial_structure.discover(context.data,context.frozen,working,snapshot,
            additional_owners=companion_owners,unchanged_declarations=companion_declarations,
            unchanged_resources=retained_modules,**discovery)
        if structure is None:raise ValueError('Addressed preparation needs a whole source owner declaration')
        dependent_files,stationary_content,stationary_types,dependent_streams,dependent_resources=dependent_declarations(context,structure,snapshot)
        predefined_files,predefined_resources,predefined_retargets,predefined_bodies=object_resources.addressed_predefined_inputs(
            context,structure,unavailable_sources)
        dependent_files.update(predefined_files)
        dependent_resources.update(predefined_resources)
        if dependent_files or predefined_retargets:
            predefined_owners={row['owner_id'] for row in predefined_retargets.values()}|predefined_bodies.keys()
            structure=partial_structure.discover(context.data,context.frozen,working,snapshot,**discovery,
                additional_owners=companion_owners|stationary_content.keys()|stationary_types.keys()|predefined_owners|
                    {row['owner_id'] for row in dependent_streams.values()},
                unchanged_declarations=companion_declarations|dependent_files,unchanged_resources=retained_modules|dependent_resources)
            if stationary_content:structure['plan']['stationary_content_retargets']=stationary_content
            if stationary_types:structure['plan']['stationary_type_retargets']=stationary_types
            structure['plan'].update(predefined_rebinding.resource_retarget_plan(predefined_retargets))
        plan=structure['plan'];selected=set(plan['object_ids']);new=set(plan['new_ids']);removed=set(plan['removed_ids'])
        supplied_forms={};created_forms={};supplied_streams={};supplied_versions={};supplied_resources={};created_resources={}
        import external_function_compile
        import projected_index_export

        supplied_functions={};function_bodies={};supplied_indexes={};supplied_bodies={}
        compiled_functions=changed_external_functions(context,structure) if resource_donor is None else {}
        index_routes=projected_index_export.workspace_routes(structure['data'],selected,structure['files'])
        index_paths={route['path'] for route in index_routes.values()}
        retained_layouts=any(key in context.data['entries'] and resources['routes'][key]['codec']=='ManagedForm'
                             for key in resources['whole'])
        planned_resource_changes=object_resources.changed(context,resources,structure,projected_indexes=index_paths) if (
            donor or resource_donor or index_routes or retained_layouts) else set()
        retained_indexes=index_routes.keys() & resources['whole'] & context.data['entries'].keys()
        if retained_indexes:
            declarations=(structure['records'].keys()|removed)&context.data['objects'].keys()
            prior={key:lifecycle.record(context.data,key,context.frozen) for key in declarations
                   if context.data['objects'][key]['definition'] is not None}
            planned_resource_changes.update(object_resources.retargeted(
                prior,structure['records'],context.data['entries'],retained_indexes,context.read,removed))
        changed_indexes={key:route for key,route in index_routes.items()
                         if key in planned_resource_changes or route['owner_id'] in new}
        compiled_indexes=changed_indexes if resource_donor is None else {}
        if donor is not None:
            created_forms=partial_form_files.supplied_created_form_routes(donor,structure)
            retained_forms=partial_form_files.addressed_retained_form_routes(
                context.data,structure,resources,planned_resource_changes)
            supplied_forms=created_forms|retained_forms
            if not supplied_forms:raise ValueError('Addressed form_cf requires matching new or changed managed-form files')
            if retained_forms:
                retargets={key:partial_form_files.retarget_pairs(plan.get('form_type_retargets',{}),
                    plan.get('form_path_retargets',{}),key) for key in retained_forms}
                supplied_streams,supplied_versions=partial_form_files.read_registered_form_streams(
                    donor,context.data,retained_forms,structure['files'],request['platform'],context.read,
                    lambda path:partial_form_files.read_frozen_form_layout(context.data,context.frozen,path),retargets=retargets)
        appearance={}
        appearance_routes={}
        if donor is None and retained_layouts:
            appearance_routes=partial_form_files.addressed_retained_form_routes(
                context.data,structure,resources,planned_resource_changes)
            appearance=partial_form_files.compile_addressed_appearance(context,appearance_routes,structure['files'],plan)
            supplied_streams.update(appearance)
            supplied_versions.update({key:str(uuid.uuid4()) for key in appearance})
        prepared_forms=supplied_forms|{key:appearance_routes[key] for key in appearance}
        supplied_paths={route[name] for route in prepared_forms.values() for name in ('path','module')}
        supplied_paths.update(route['path'] for route in compiled_indexes.values())
        if resource_donor is not None:
            supplied_resources=calculation_link_retention.supplied_resources(resources,context.data,structure,planned_resource_changes)
            created_resources=calculation_link_retention.donor_creations(resource_donor,
                calculation_link_retention.workspace_routes(structure['data'],new,structure['files'],existing=False))
            supplied_functions=changed_external_functions(context,structure)
            supplied_indexes=projected_index_export.workspace_routes(structure['data'],selected-new,
                {resources['routes'][key]['path'] for key in planned_resource_changes & resources['whole']})
            for key in selected-new:
                definition=structure['data']['objects'][key]['definition']
                if definition and definition['kind'] in external_native_donor.EDITABLE_KINDS:
                    name=definition['path']
                    if name in structure['files'] and not object_resources.source_equal(
                            context,resources,name,structure['files'][name]):
                        supplied_bodies[key]=name
            if not (supplied_resources or created_resources or supplied_functions or supplied_indexes or supplied_bodies):
                raise ValueError('Addressed resource_cf needs changed calculation data, indexes, external functions or table declarations')
            if supplied_functions:
                function_bodies=native_collections.read_external_function_donor(
                    resource_donor,context.root,request['platform'],supplied_functions)
            if supplied_resources:
                streams,versions=calculation_link_retention.read_supplied_resources(
                    resource_donor,context.root,supplied_resources,context.read)
                supplied_streams.update(streams)
                supplied_versions.update(versions)
            if supplied_indexes:
                streams,versions=projected_index_export.read_donor(resource_donor,context.root,request['platform'],
                    supplied_indexes,structure['files'])
                supplied_streams.update(streams)
                supplied_versions.update(versions)
            supplied_paths.update(route['path'] for route in (*supplied_resources.values(),*created_resources.values(),*supplied_indexes.values()))
        retained=plan.get('opaque_relocations',{})
        if plan.get('root_renames'):
            root_registration_edits.verify_renames(context.data,plan['root_renames'],context.objects,
                plan.get('root_registrations',{}),plan['new_objects'])
        if (oid not in selected and not native_root_lifecycle
                or any(key not in context.objects and key not in new for key in selected)):
            raise ValueError('Addressed lifecycle must include its selected source owner')
        xml_selected=selected-{context.root} if native_root_lifecycle else selected
        search_aliases={}
        for key in xml_selected-new-set(plan.get('relocated_objects',{})):
            definition=context.data['objects'][key]['definition']
            if definition is None or definition['kind']!='CalculationRegister':continue
            name=definition['path']
            if name not in structure['files']:continue
            frozen=frozen_bytes(context.frozen,name,context.data['files'][name])
            if (calculation_register_search.equivalent_default(name,frozen,structure['files'][name],key,definition['name'])
                    and calculation_register_search.from_native(context.read({key})[key],request['platform'],
                        key,definition['name'])==calculation_register_search.DEFAULT):
                search_aliases[name]=key
        if not root_edit and not root_assets and not new and not removed and not removed_modules and not plan.get('relocated_objects') and all(
                name in search_aliases or object_resources.source_equal(context,resources,name,raw)
                for name,raw in structure['files'].items()) and not (replaced-structure['files'].keys()):
            if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
            return dict(has_changes=False,source_files={name:(context.frozen/name).read_bytes() for name in structure['files'] if name in context.data['files']},
                target_files=structure['files'],review=dict(has_changes=False,changed_files=[],deleted_files=[],diff='',
                    complete_cf_required=False,captured=False,committed=False))
        edited={name for name,raw in structure['files'].items() if name not in search_aliases
                and (name not in context.data['files'] or repository_cache.digest(raw)!=context.data['files'][name]['sha256'])}
        exchange=standalone_plan(context,structure,resources)
        if exchange:plan['standalone_exchange']=exchange
        preserved_children=xml_selected-new-set(plan['owner_ids'])-set(plan.get('relocated_objects',{}))
        preserved_classes=bootstrap_context.unchanged_classes(context.data,context.frozen,structure,xml_selected-new-preserved_children)
        native_root=native_root_lifecycle
        if not native_root:
            try:context.declaration(context.root)
            except object_xml_changes.ExportUnavailable:
                if context.root in selected:raise
                native_root=True
        participants=addressed_exchange_content.Participants(context,structure)
        compiler_structure=structure
        if root_assets:
            root_inputs=root_assets.compiler_inputs(structure['data'],work)
            compiler_structure=dict(structure,files={**structure['files'],**root_inputs})
        selection=compilation_selection(context,compiler_structure,native_root=native_root,
            preserve_children=preserved_children,preserve_classes=preserved_classes,exchange_participants=participants,
            project_subsystems=bool(root_assets and addressed_root_resources.includes_subsystems(root_assets.routes)),
            supplied_functions=supplied_functions)
        if root_assets:root_assets.include_dependencies(selection,structure['data'])
        form_context={};source_bindings={}
        import native_input_context
        for key in xml_selected-new:
            definition=structure['data']['objects'][key]['definition']
            form=definition['kind'] in ('Form','CommonForm')
            prior=context.data['objects'][key]['definition']['path']
            if form:prior=prior[:-4]+'/Ext/Form.xml'
            if prior in context.data['files']:
                raw=frozen_bytes(context.frozen,prior,context.data['files'][prior])
                native_input_context.addressed(selection,prior,raw,source_owners=source_bindings.setdefault(key,set()))
            if not form:continue
            path=definition['path'][:-4]+'/Ext/Form.xml'
            if path in structure['files']:continue
            if definition['path']!=context.data['objects'][key]['definition']['path']:
                raise ValueError('Materialize the whole renamed form layout: '+path)
            selection.resource(key,'ManagedForm')
            form_context[key]=selection.resource_files[path].decode('utf-8-sig')
        selection.closure()
        files=selection.files()
        clearing=object_resources.clear_intents(resources,structure['files']) | historical_removals.keys()
        clear_paths={resources['routes'][key]['path'] for key in clearing}
        for path in structure['files']:
            if any(path!=primary and path.startswith(str(Path(primary).with_suffix('')).replace('\\','/')+'/') for primary in clear_paths):
                raise ValueError('Empty resource has supplied companion files: '+path)
        files=object_resources.compilation_files(context.data,context.frozen,resources,files,clearing)
        if exchange:
            name=standalone_exchange.PATH
            if exchange.get('retained'):files.pop(name)
            else:files[name]=standalone_exchange.project(files[name],exchange)
        from export_snapshot import write_files
        selected_definitions=[structure['data']['objects'][key]['definition'] for key in xml_selected]
        form_paths={row['path'][:-4]+'/Ext/Form.xml' for row in selected_definitions if row and row['kind'] in ('Form','CommonForm')}
        directory=work/'compiled-source'
        compiler_files={name:raw for name,raw in files.items() if name not in supplied_paths} if supplied_paths else files
        compiler_files=projected_index_export.compiler_files(structure['data'],xml_selected,compiler_files)
        function_targets=external_function_compile.declarations(structure['data'],compiled_functions,structure['files'])
        if function_targets:
            compiler_files=external_function_compile.prune(compiler_files,function_targets)
        candidate=work/'compiled.cf'
        roles=plan.get('root_default_roles')
        language=plan.get('root_default_language')
        text_properties=plan.get('root_properties')
        explicit_roles=roles if roles and roles.get('explicit') else None
        property_body=None
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=request['executable']),compiler_timeout_seconds=request.get('compiler_timeout_seconds')),base_free=True) as compiler:
            import external_form_creation
            import form_conditional_appearance

            bindings={path:row['owner_id']+'.0' for path,row in resources['files'].items()
                      if path in form_paths & edited and set(row['streams'])=={row['owner_id']+'.0'}}
            compiler_files, projected_appearance = form_conditional_appearance.prepare_workspace_edits(
                compiler,request['platform'],context.data,context.frozen,compiler_files,bindings,context.read)
            ibcmd_backend.write_bootstrap_source(directory,compiler_files,form_paths=form_paths & edited)
            external_forms=external_form_creation.existing_layout_routes(
                context.data,compiler_files,{key+'.0' for key in xml_selected-new})
            external_forms={key:row for key,row in external_forms.items() if row['paths'][0] in edited}
            external_paths={path for route in external_forms.values() for path in route['paths']}
            contextual_forms=(external_forms and not (new or removed or root_edit or supplied_paths)
                              and {row['owner_id'] for row in external_forms.values()}==xml_selected and edited<=external_paths)
            if supplied_bodies or contextual_forms:
                if supplied_bodies:
                    if (new or removed or root_edit or root_assets or supplied_paths or removed_modules
                            or supplied_functions or supplied_bodies.keys()!=xml_selected
                            or edited!=set(supplied_bodies.values())):
                        raise ValueError('Addressed resource_cf requires whole existing external object declarations in one packet')
                    updates,versions=external_native_donor.read(resource_donor,context.root,request['platform'],
                        set(supplied_bodies),context.rows,context.read)
                else:
                    updates,versions=external_form_creation.compile_context_layouts(
                        compiler,selection.data,context.image[context.root],request['platform'],external_forms,compiler_files)
                frames={key:docs[0] for key,docs in context.objects.items()}
                image,_=object_xml_changes.native_rows(context.image|updates,frames,context.rows,oid)
                image['versions']=repository_cache.version_bytes(repository_cache.versions(image['versions'])|versions)
                cf_records.write_cf(candidate,image,file_backed=True)
            else:
                try:compiler.execute('cf','bootstrap',directory,candidate,'--platform',request['platform'],'--base-free')
                except ibcmd_backend.CompilationRejected:
                    import retained_form_attributes

                    if not retained_form_attributes.bootstrap(compiler,work,candidate,platform=request['platform'],
                            data=context.data,frozen=context.frozen,files=compiler_files,
                            paths=(form_paths & edited)-supplied_paths-{edit.path for edit in projected_appearance.values()},
                            bindings=bindings,read_original=context.read):
                        raise
            form_conditional_appearance.restore_workspace_cf(
                compiler,request['platform'],candidate,projected_appearance)
            if explicit_roles or language or text_properties:
                property_body=root_registration_edits.compile_root_properties(
                    compiler,context.data,context.image[context.root],request['platform'],roles=explicit_roles,
                    language=language,text_properties=text_properties)
            if compiled_indexes:
                import projected_index_compile

                streams,versions=projected_index_compile.compile_streams(compiler,request['platform'],context.root,
                    lambda keys:cf_records.read_records(candidate,keys-{context.root})|{context.root:context.image[context.root]},
                    compiled_indexes,files)
                supplied_streams.update(streams)
                supplied_versions.update(versions)
            function_blocks=external_function_compile.compile_declarations(compiler,request['platform'],context.root,
                context.image.__getitem__,function_targets,lambda:object_resources.xml_records(files))
        names,service=cf_records.record_fingerprints(candidate)
        if exchange and not exchange.get('retained'):
            candidate=install_standalone(candidate,names,exchange,context.image)
            if supplied_paths:names,service=cf_records.record_fingerprints(candidate)
        if supplied_paths:
            if created_forms:
                new_streams,new_versions=partial_form_files.read_created_form_streams(
                    donor,lambda names:cf_records.read_records(candidate,names),structure,created_forms,request['platform'])
                supplied_streams.update(new_streams)
                supplied_versions.update(new_versions)
            if created_resources:
                new_streams,new_versions=calculation_link_retention.read_supplied_resources(
                    resource_donor,context.root,created_resources,lambda keys:cf_records.read_records(candidate,keys),
                    creation_platform=request['platform'])
                supplied_streams.update(new_streams)
                supplied_versions.update(new_versions)
            updates=supplied_streams|{'versions':repository_cache.version_bytes(repository_cache.versions(service['versions'])|supplied_versions)}
            installed=work/'compiled-with-resources.cf'
            names=cf_records.replace_records(candidate,installed,updates,expected_source=names,file_backed=True)
            candidate=installed
        root_updates,root_review=root_assets.verify(candidate,names) if root_assets else ({},{})
        required=((selection.used|selection.external_type_owners)-new)|removed|{context.root}
        declaration_ids=required-participants.declarations.keys()
        if native_root:declaration_ids.discard(context.root)
        required.update(retained)
        for key,proof in retained.items():
            lifecycle.verify_relocated_source(context.data,context.rows,key,proof,context.frames[key],context.image[key])
        if root_edit:
            replacements=root_registration_edits.replacements(root_edit.collections)
            carried={cls:[key for key in members if key not in selection.used] for cls,members in replacements.items()}
            carried={cls:ids for cls,ids in carried.items() if ids}
            if any(set(ids)&new for ids in carried.values()):raise ValueError('Compiler omitted a new root registration')
            carried_positions=root_registration_edits.carried_positions(root_edit.collections,carried)
            shifted={key for key,(old,final) in carried_positions.items() if old!=final}
            # A shifted member needs its descriptor and original body but not
            # an XML export when it was outside the compilation context.
            required.update(shifted)
            plan.update(carried_root_members=carried,opaque_root_position_ids=sorted(shifted))
            for entry in root_edit.collections.values():
                previous={key:i for i,key in enumerate(entry['before'])}
                required.update(key for i,key in enumerate(entry['after']) if key in previous and previous[key]!=i)
        opaque_languages=set()
        for key in sorted(declaration_ids):
            try:context.declaration(key)
            except object_xml_changes.ExportUnavailable:
                if not root_edit or key not in removed or context.rows[key]['class_id']!=root_registration_edits.classes()['Language']:
                    raise
                opaque_languages.add(key)
        opaque_removal_proof={}
        if opaque_languages:
            import opaque_root_removals

            declaration_ids.difference_update(opaque_languages)
            records=context.read(opaque_languages)
            platform=request['platform']
            opaque_removal_proof=opaque_root_removals.prove(context.data,records,opaque_languages,platform)
            opaque_root_removals.verify_context(context.data,records,opaque_removal_proof,context.objects,
                {'objects':context.rows},platform)
        source_records={key:lifecycle.record(context.data,key,context.frozen) for key in declaration_ids}
        target_records={key:dict(row) for key,row in source_records.items() if key not in removed}
        for key in xml_selected:
            row=structure['data']['objects'][key];definition=row['definition'];name=definition['path']
            node=source_records[key]['node'] if name in dependent_files or name in companion_declarations else partial.metadata(working/name,key)
            target_records[key]=dict(id=key,kind=definition['kind'],name=definition['name'],path=name,parent_id=row['parent_id'],node=node,
                xml=structure['files'][name].decode('utf-8-sig'))
        changed_resources=object_resources.changed(context,resources,structure,projected_indexes=index_paths)
        reorders=reordered_owners(context,structure,resources,changed_resources)
        if reorders:
            for key in dependent_reorders(context,reorders,source_records,target_records,resources,structure['files'],removed):
                del reorders[key]
        # Strong source links can name a type which disappeared from target XML.
        # Bind those real declarations too, so removing/changing a reference
        # can retire its previous managed relation instead of preserving it as
        # opaque merely because target compilation no longer needs the owner.
        supplemental=set();source_common=set()
        for key in xml_selected-new-reorders.keys():
            linked={oid for oid,flag in native.metadata_relations(context.objects[key][0][14]).items()
                if flag==1 and oid in context.objects and not (context.rows[oid]['parent_id']==key
                    and (key in preserved_children or context.rows[oid]['class_id'] in preserved_classes.get(key,())))}
            # A command alone cannot discharge a strong form type dependency.
            linked.update(set(context.source_dependencies.get(key,()))-source_bindings.get(key,set()))
            if source_records[key]['kind'] in ('Form','CommonForm'):
                path=source_records[key]['path'][:-4]+'/Ext/Form.xml'
                if proof:=selection.input_types.get((path,True)):
                    proof.check_types(context.image[key+'.0'])
                    linked.difference_update(owner for _,owner in proof.types.values())
                    linked.difference_update(proof.crossed)
            if source_records[key]['kind']=='CommonAttribute':
                source_body=native.Parser(context.image[key].decode('utf-8-sig')).documents()
                linked.difference_update(common_attribute_references.roles(source_body))
                source_common.add(key)
            supplemental.update(linked)
        if source_common:
            # The same object may also be used by an ordinary type/reference
            # field. Rebuild the old closure with the same typed UUID rules.
            source_files={source_records[key]['path']:source_records[key]['xml'].encode('utf-8') for key in source_common}
            if native_root:
                source_selection=compilation_selection(context,dict(data=context.data,files=source_files,
                    plan=dict(new_ids=[],object_ids=sorted(source_common))),native_root=True)
            else:source_selection=object_bootstrap.Selection(context,source_common,source_files)
            supplemental.update(source_selection.closure())
        for key in supplemental-required:
            try:context.declaration(key)
            except object_xml_changes.ExportUnavailable:
                if participants.bind(key,previous=True) is None:raise
                continue
            source_records[key]=lifecycle.record(context.data,key,context.frozen)
            target_records.setdefault(key,dict(source_records[key]))
        required.update(supplemental)
        required.update(selection.selector_owners)
        identities={identity:key for key in xml_selected for identity in (key,*compiled_graph.features(target_records[key]))}
        if root_edit:identities[context.root]=context.root
        owned={name:identities[name.split('.',1)[0]] for name in names if name.split('.',1)[0] in identities}
        retargeted=object_resources.retargeted(source_records,target_records,context.data['entries'],
            resources['whole']|dependent_streams.keys(),context.read,removed)
        if not dependent_streams.keys()<=retargeted.keys():
            raise ValueError('Missing source UUID binding for an unchanged addressed dependent resource')
        retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,context.read,removed)
        if not (stationary_content.keys()|stationary_types.keys())<=retargeted_bodies.keys():
            raise ValueError('Missing source UUID binding for unchanged addressed declarations')
        value_proof=predefined_rebinding.proof(source_records,target_records,context.data['entries'],structure['files'],
                                             selected-new,context.read,platform=request['platform'])
        predefined_rebinding.verify_retargets(value_proof,predefined_retargets,predefined_bodies)
        changed_resources.update(value_proof.get('streams',{}))
        changed_resources.update(retargeted)
        if exchange and exchange.get('retained') and exchange['key'] in changed_resources:
            raise ValueError('Unverified standalone layout cannot change native references')
        wanted=selected|{name for name,key in owned.items() if key in new}
        wanted.update(changed_resources & names.keys())
        wanted.update(name for name,row in structure['data']['entries'].items() if name not in resources['requested'] and row['owner_id'] in selected and edited & set(row['outputs']))
        wanted.difference_update(clearing)
        wanted.difference_update(removed_modules)
        unchanged_bodies=partial_compilation.unchanged_metadata(context.data,context.frozen,structure['files'],xml_selected-new)|set(search_aliases.values())
        preserved_bodies=unchanged_bodies-set(plan['owner_ids'])-retargeted_bodies.keys()-value_proof.get('bodies',{}).keys()
        compiled=cf_records.read_records(candidate,wanted-preserved_bodies)
        compiled.update(context.read(preserved_bodies))
        calculation_routes=calculation_link_retention.workspace_routes(
            structure['data'],selected,structure['files'],existing=False)
        calculation_link_retention.restore_updates(compiled,calculation_routes,
            context.data['entries'],context.read,files=files,
            read_compiled=lambda keys:cf_records.read_records(candidate,keys))
        root_proof=None
        if root_edit:
            root=context.root
            children=root_registration_edits.children(context.data)
            before_root=context.image[root]
            compiled[root],root_proof=native_collections.transplant_root(before_root,compiled[root],root,request['platform'],
                children,replacements,carried=carried,default_roles=roles,default_language=language,
                text_properties=text_properties,property_body=property_body)
            if root_proof!=native_collections.verify_root_transplant(before_root,compiled[root],root,request['platform'],
                    children,replacements,carried=carried,default_roles=roles,default_language=language,
                    text_properties=text_properties):
                raise ValueError('Prepared root collections differ from the verified plan')
        elif context.root in compiled and 'Configuration.xml' in structure['files']:
            import root_prefix_projection

            root=context.root
            compiled[root]=root_prefix_projection.restore_xml_body(context.image[root],compiled[root],root,
                request['platform'],structure['files']['Configuration.xml'])
        module_paths,module_baseline=object_resources.scoped_module_paths(
            context.data,context.frozen,resources,compiled.keys(),structure['files'])
        if module_paths:
            import module_commit
            source_modules=context.read(module_paths.keys())
            with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=request['executable']),
                    compiler_timeout_seconds=request.get('compiler_timeout_seconds')),base_free=True) as compiler:
                packed=module_commit.recover_modules(
                    compiler,compiler.work,source_modules,compiled.get,module_paths,module_baseline,structure['files'])
                compiled.update((key,native.inflate(blob.read_bytes())) for key,blob in packed.items())
        preserved_collections={}
        for key,orders in reorders.items():
            kind=target_records[key]['kind'];children=dict(metadata_context.children(context.objects[key][0]))
            compiled[key]=native_collections.reorder(context.image[key],compiled[key],key,kind,request['platform'],children,orders)
        for key in sorted((preserved_children|preserved_classes.keys())-preserved_bodies-reorders.keys()):
            children={oid:row['class_id'] for oid,row in context.rows.items() if row['parent_id']==key}
            compiled[key],preserved_collections[key]=native_collections.preserve(context.image[key],compiled[key],key,
                structure['data']['objects'][key]['definition']['kind'],request['platform'],children,classes=preserved_classes.get(key))
        retained_collections={}
        for key,collections in plan.get('carried_collections',{}).items():
            children={child:row['class_id'] for child,row in context.rows.items() if row['parent_id']==key}
            kind=context.data['objects'][key]['definition']['kind']
            original=context.image[key]
            compiled[key],proof=native_collections.restore_members(original,compiled[key],key,kind,
                request['platform'],children,collections)
            _,checked=native_collections.restore_members(original,compiled[key],key,kind,
                request['platform'],children,collections,reviewing=True)
            if checked!=proof:raise ValueError('Prepared retained collections differ from the verified plan')
            retained_collections[key]=proof
        preserved_functions = {}
        for key in selection.external_functions.keys() - preserved_bodies:
            compiled[key], preserved_functions[key] = native_collections.preserve_external_functions(
                context.image[key], compiled[key], key, selection.external_functions[key])
        supplied_function_proofs={}
        for key,members in supplied_functions.items():
            compiled[key],supplied_function_proofs[key]=native_collections.preserve_external_functions(
                function_bodies[key],compiled[key],key,members)
        compiled_function_proofs={}
        for key,members in compiled_functions.items():
            compiled[key],compiled_function_proofs[key]=native_collections.install_external_functions(
                compiled[key],key,members,function_blocks[key])
        before=context.read(required);after={key:raw for key,raw in before.items() if key not in removed};after.update(compiled)
        dropped={name for name in resources['whole'] & changed_resources if (name not in names or name in clearing) and name in context.image}|resources['retired'].keys()
        dropped.difference_update(key for key,proof in removed_modules.items() if proof['owner_id'] in removed)
        changed=set(dropped)
        for name,raw in compiled.items():
            if owned[name] not in new:
                source=context.read({name})[name] if name in context.data['entries'] else None
                if raw!=source:changed.add(name)
        if not predefined_retargets.keys()<=changed-dropped:
            raise ValueError('Compiled predefined resource retargeting has no native stream delta')
        for name in dropped:after.pop(name,None)
        value_streams=set()
        for owner,codecs in selection.resources.items():
            if owner not in context.rows or owner in removed or 'Predefined' not in codecs:continue
            kind=structure['data']['objects'][owner]['definition']['kind']
            value_streams.update(owner+suffix for suffix,route in native_streams.routes(kind).items()
                if route['codec']=='Predefined' and owner+suffix in context.rows[owner]['externals'])
        # A retained named value is part of the final type index even when its
        # stream has no delta and will never appear in the packet payload.
        value_context=context.read((value_streams & names.keys())-after.keys()-dropped)
        before.update(value_context);after.update(value_context)
        root_links={}
        if root_updates:
            before.update(root_assets.old)
            after.update({name:raw for name,raw in root_assets.old.items() if name not in root_updates})
            for name,raw in root_updates.items():
                if raw is None:
                    after.pop(name,None);dropped.add(name)
                else:after[name]=raw
                owned[name]=context.root
            changed.update(root_updates)
            plan['opaque_root_streams']=sorted(root_updates)
            root_links=lifecycle.opaque_root_links(context.root,context.frames[context.root],root_assets.native_snapshot,
                before,after,root_updates.keys(),request['platform'])
        for name in changed:
            if name not in context.data['entries']:
                outputs=[path for path,row in resources['files'].items() if name in row['streams']]
                context.data['entries'][name]=dict(owner_id=owned[name],outputs=outputs,status='supported' if outputs else 'opaque')
        source_assets_map=native_streams.asset_owners(source_records)
        for key in xml_selected-new:
            resource_roles=native_streams.roles(source_records[key]['kind'],key,context.rows[key]['externals'],source_assets_map)
            needed={name for name,role in resource_roles.items() if role in native_streams.STRUCTURED_ROLES}
            needed.update(name for name in changed if name!=key and context.data['entries'][name]['owner_id']==key and name in context.rows[key]['externals'])
            before.update(context.read(needed));after.update({name:compiled.get(name,context.image[name]) for name in needed if name not in dropped})
        participant_proof=participants.verify(before,after)
        partial_structure.verify_stationary_content(stationary_content,before,after,context.data['objects'],structure['files'])
        partial_structure.verify_stationary_types(stationary_types,before,after)
        form_style_retargets={}
        for key,proof in dependent_streams.items():
            if proof['role']!='managed-form':continue
            row=form_style_retargets[key]=dict(proof,style_items=proof['references'])
            module=proof['path'].removesuffix('.xml')+'/Module.bsl'
            if module in snapshot:row['module_path']=module
        partial_form_files.verify_retargets({},form_style_retargets,before,after,structure['files'])
        partial_resource_files.verify_reference_retargets(
            {key:proof for key,proof in dependent_streams.items() if key not in form_style_retargets},before,after)
        submitted=work/'submitted';write_files(submitted,structure['files'],exclusive=True)
        source_names={name for name in context.data['files']
            if name in snapshot or name in replaced or name in dependent_files or name in companion_declarations or name in retained_modules
                or name in dependent_resources or name in plan.get('renamed_paths',{})
                or removed & set(context.data['files'][name]['owner_ids'])}
        original={name:(context.frozen/name).read_bytes() for name in source_names}
        bindings={name:key for key,row in structure['data']['entries'].items() if key in changed and key not in dropped
                  for name in row['outputs'] if name in structure['files'] or name in source_names}
        targets=structure['files']
        if removed:
            # The removed sibling's declaration can be loaded by the binding check after discovery.
            displaced=partial_structure.displaced_outputs(context.data['files'],removed,plan.get('renamed_paths',{}))
            partial_structure.record_reoccupied_paths(plan,context.data['files'],displaced.union(plan.get('reoccupied_paths',())))
        origins=object_changes.file_origins(plan.get('renamed_paths',{}),targets,plan.get('replaced_paths',()))
        def unchanged(name):
            old=origins.get(name,name)
            return name in search_aliases or (old in original and name in targets
                and xml_compare.file_equal(name,original[old],targets[name]))
        native_changes=object_changes.native_file_changes(bindings,changed,unchanged)
        changed_files=edited|native_changes.keys()|(origins.keys()&targets.keys())
        deleted_files=source_names-targets.keys()
        difference=removal_diff
        move_review={}
        for name,prior,deleted in object_changes.review_paths(changed_files,deleted_files,origins,targets,native_changes,
                                                              sources=plan.get('reoccupied_paths',())):
            if root_edit and name==collection_file:
                difference+=root_registration_edits.diff(root_edit.collections,roles,language,text_properties)
                continue
            left=original.get(prior,b'');right=b'' if deleted else targets[name]
            object_changes.record_move(move_review,prior,name,left,right)
            if name in unavailable_sources:
                difference+=object_changes.unavailable_source_note(name,unavailable_sources[name])
            difference+=object_changes.file_diff(left,right,name,before_name=prior,deleted=deleted,added=prior is None)
        for name,key in sorted(native_changes.items()):difference+=object_changes.native_file_note(name,key)
        if root_assets:difference+=root_review['diff']
        (work/'changes.diff').write_text(difference,encoding='utf-8')
        review=dict(plan,addressed=True,repository_id=request['sources']['repository_id'],changed_records=sorted(changed),
            added_records=sorted(name for name,key in owned.items() if key in new),compiled_cf_sha256=limits.file_digest(candidate),
            diff_sha256=limits.file_digest(work/'changes.diff'))
        if supplied_forms:review['supplied_form_records']=sorted(supplied_forms)
        if supplied_resources or created_resources or supplied_indexes:
            review['supplied_resource_records']=sorted(supplied_resources.keys()|created_resources.keys()|supplied_indexes.keys())
        if compiled_indexes:review['compiled_information_index_records']=sorted(compiled_indexes)
        if historical_removals:review['historical_resource_removals']=historical_removals
        if root_edit:review['root_collection_proof']=root_proof
        if opaque_removal_proof:review['opaque_root_removals']=opaque_removal_proof
        if participant_proof:review['exchange_plan_target_context']=participant_proof
        references=dict(sorted(selection.common_references.bindings.items()))
        if references:
            review['common_attribute_references']=references
            common_attribute_context.verify_current(review,context.objects,context.root)
        if retargeted:review['retargeted_streams']=retargeted
        if retargeted_bodies:review['retargeted_bodies']=retargeted_bodies
        if value_proof:review['retargeted_values']=value_proof
        if unavailable_sources:review['unavailable_source_xml']=unavailable_sources
        if root_removed:
            review['root_resource_removals']={row['path']:context.rows[context.root]['externals'][key] for key,row in root_removed.items()}
        options=dict(request,context=context.supplied.get('context'),snapshots=context.encoded,repository=request['sources']['repository'],
            repository_version=request['sources']['repository_version'],compilation_directory=str(work),review_sha256=repository_cache.digest(json.dumps(review,sort_keys=True).encode()),
            _source_descriptors={**context.snapshot_descriptors,oid:request['sources']['description']},_form_context=form_context,
            _native_form_targets=selection.form_targets,_native_input_types=selection.input_types)
        # Render only final selected records with the same scoped converter;
        # source snapshots and target metadata are never conflated.
        definitions={row['definition']['path']:key for key,row in structure['data']['objects'].items() if row['definition']}
        inverse_resources=object_resources.plan_records(source_records,target_records,structure['files'])
        prefixes=sorted(((path[:-4]+'/',key) for path,key in definitions.items()),key=lambda item:len(item[0]),reverse=True)
        def file_owner(name):
            if name in definitions:return definitions[name]
            if name.startswith('Ext/'):return context.root
            return next((owner for prefix,owner in prefixes if name.startswith(prefix)),None)
        empty_exports=[]
        def verify_projected(projected):
            preview_image={name:raw for name,raw in context.image.items() if name not in set(plan['removed_records'])|dropped};preview_image.update(compiled)
            preview_image.update((name,raw) for name,raw in root_updates.items() if raw is not None)
            sources=target_sources(projected,preview_image)
            for key in xml_selected:
                keys=({name for name in owned if owned[name]==key and name!=key} if key in new else
                    {name for name,row in structure['data']['entries'].items() if name!=key and row['owner_id']==key
                     and set(row['outputs']) & set(structure['files'])})
                keys.update(name for name in resources['requested'] if name in preview_image and owned.get(name)==key)
                keys.difference_update(dropped)
                def inverse(files,names):
                    checked=compilation_selection(context,dict(structure,files={**structure['files'],**files}),native_root=native_root,
                        preserve_children=preserved_children,preserve_classes=preserved_classes,exchange_participants=participants,
                        supplied_functions=supplied_functions)
                    checked.resource_files.update(selection.resource_files)
                    object_resources.verify_source(context,key,files,names,selection=checked,image=preview_image)
                rendered=object_xml_changes.export(Path(request['executable']),request['platform'],sources,key,work/('verify-'+key),
                    selected_assets=keys,verify_form_owner=True,diagnostic_verifier=inverse,
                    allow_external_source_projection=key in supplied_functions or key in compiled_functions)
                if any(file_owner(name) is None for name in rendered):raise ValueError('Unowned addressed lifecycle compiler output')
                rendered={name:raw for name,raw in rendered.items() if file_owner(name)==key}
                expected={name:raw for name,raw in structure['files'].items() if plan['submitted_files'][name]['owner_ids']==[key]}
                if exchange and standalone_exchange.PATH in expected:
                    name=standalone_exchange.PATH
                    standalone_exchange.verify(preview_image[exchange['key']],exchange)
                    expected[name]=standalone_exchange.project(expected[name],exchange)
                rendered,admitted=object_resources.normalize_empty_exports(inverse_resources,expected,rendered,preview_image,target_records)
                empty_exports.extend(admitted)
                difference_names=[]
                record=target_records[key]
                for name in sorted(rendered.keys()|expected.keys()):
                    target=expected.get(name);actual=rendered.get(name)
                    if object_commit.matches_addressed_export(name,target,actual,record,preview_image[key],
                            request['platform'],changed=name in edited):
                        continue
                    if record['kind']=='ExternalDataSource' and name==record['path']:
                        import external_function_types

                        metadata={oid:docs[0] for oid,docs in projected.items()}
                        if external_function_types.matches_legacy(name,target,actual,key,lambda:preview_image[key],
                                lambda ids:external_function_types.record_aliases(ids,metadata,preview_image,
                                    request['platform'],lambda owner:object_xml_changes.metadata_name(metadata,owner))):
                            continue
                    difference_names.append(name)
                if difference_names:
                    raise ValueError('Addressed lifecycle reverse export differs from whole target files: '+', '.join(difference_names))
        binding_data=context.data
        if native_root:
            rows=dict(context.data['objects'])
            rows[context.root]=dict(rows[context.root],definition=None)
            binding_data=dict(context.data,objects=rows)
        state=dict(root_id=context.root,objects=context.rows,platform=request['platform'])
        dto=lifecycle.bind_compiled(options,review,binding_data,state,context.rows,context.objects,context.frames,
            source_records,target_records,before,after,structure,context.encoded,required,None,context.folder,
            read_source=context.read,ensure_declaration=context.declaration,on_projected=verify_projected,reorders=reorders,
            iter_source_bodies=context.iter_bodies,root_links=root_links,compact_root=compact_root)
        if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
        if donor is not None and partial_compilation.stamp(donor)!=donor_stamp:
            raise ValueError('form_cf changed during addressed compilation')
        if resource_donor is not None and partial_compilation.stamp(resource_donor)!=resource_stamp:
            raise ValueError('resource_cf changed during addressed compilation')
        dto['review'].update(move_review)
        for field in ('replaced_paths','reoccupied_paths','renamed_paths'):
            if plan.get(field):dto['review'][field]=plan[field]
        dto['review'].update(diff=difference,changed_files=sorted(changed_files),deleted_files=sorted(deleted_files),
            compiler='native-cf-addressed-external-body' if supplied_bodies else 'ibcmd-bootstrap-addressed-lifecycle',complete_cf_required=False,
            preserved_body_ids=sorted(preserved_bodies),
            omitted_empty_files=sorted(empty_exports),
            compilation_context=dict(object_ids=sorted(selection.used),body_ids=sorted(context.frames),stream_names=sorted(set(context.image)-context.objects.keys()),
                preserved_children=sorted(preserved_children),preserved_classes=preserved_classes,native_collections=preserved_collections))
        if plan.get('projected_reference_files'):
            dto['review']['projected_reference_files']=plan['projected_reference_files']
        if references:dto['review']['compilation_context']['common_attribute_references']=references
        dto['review'].update(external_native_donor.body_report(supplied_bodies))
        if preserved_functions:dto['review']['compilation_context']['native_functions']=preserved_functions
        if supplied_function_proofs:dto['review']['supplied_external_functions']=supplied_function_proofs
        if compiled_function_proofs:dto['review']['compiled_external_functions']=compiled_function_proofs
        if retained_collections:
            dto['review']['compilation_context']['carried_collection_proof']=retained_collections
            dto['review']['retained_descendants']=sorted(retained)
        if native_root:dto['review']['compilation_context']['native_root']=True
        if compact_root:dto['review']['compilation_context']['compact_root_inventory']=True
        if root_edit:
            dto['review'].update(root_registrations=root_edit.collections,root_collection_proof=root_proof)
        if root_removed:dto['review']['root_resource_removals']=review['root_resource_removals']
        if removed_modules:
            dto['review']['module_removals']={proof['path']:proof['version'] for proof in removed_modules.values()}
            dto['review']['deleted_files']=sorted(set(dto['review']['deleted_files'])|dto['review']['module_removals'].keys())
        if root_assets:
            dto['review']['changed_files']=sorted(set(dto['review']['changed_files'])|set(root_review['changed_files']))
            dto['review']['deleted_files']=sorted(set(dto['review']['deleted_files'])|set(root_review['deleted_files']))
            if root_updates:dto['review']['root_resource_changes']=sorted(root_updates)
            for field in ('root_resource_removals','standalone_exchange'):
                if field in root_review:dto['review'][field]=root_review[field]
            original.update(root_assets.original)
        target=structure['files'] if root_assets is None else {**structure['files'],**root_assets.submitted}
        dto.update(source_files=original,target_files=target)
        return dto
