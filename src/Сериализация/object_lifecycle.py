"""Stored lifecycle preparation from addressed snapshots and whole parent XML.

Collection planning, application compilation and graph allocation are shared
with partial preparation. No complete source CF or synthetic application data.
"""
import base64,copy,json,tempfile,uuid
from pathlib import Path

import bootstrap_context,compiled_graph,ibcmd_backend,metadata_context,metadata_structure
import common_attribute_context,common_attribute_references
import native_configuration_reader,native_content,native_metadata as native,native_streams
import object_bootstrap,object_changes,object_xml_changes
import partial_baseline as partial,partial_structure,partial_structure_preparation as lifecycle,partial_compilation
import partial_dependencies,partial_resource_files
import repository_cache,resource_limits as limits,xml_compare,xml_namespaces
import object_resources
import predefined_rebinding
import native_collections
import standalone_exchange


class Selection(bootstrap_context.Selection):
    def __init__(self,context,structure,*,preserve_children=(),preserve_classes=None,
                 context_root=False,project_subsystems=False):
        self.context=context;self.new=set(structure['plan']['new_ids'])
        self.context_root=context_root
        selected=set(structure['plan']['object_ids'])
        references=common_attribute_context.AddressedResolver(structure['data'],context,selected)
        files=references.bind_submitted(selected,structure['files'])
        super().__init__(structure['data'],context.frozen,selected,files,
            preserve_children=preserve_children,preserve_classes=preserve_classes,
            project_subsystems=project_subsystems or 'standalone_exchange' in structure['plan'],common_references=references)
        bootstrap_context.verify_preserved(self)

    def text(self,key):
        """Read real declarations without pulling unselected form resources."""
        if key not in self.new and not (self.context_root and key==self.root):
            self.context.declaration(key)
            name=self.context.data['objects'][key]['definition']['path']
            self.data['files'].setdefault(name,self.context.data['files'][name])
        return super().text(key)

    def resource(self,key,codec):
        if key in self.new:raise ValueError('New lifecycle resource must be supplied as a whole file')
        self.context.resources(key,codec=codec)
        self.data['files'].update(self.context.data['files'])
        for name,row in self.context.data['entries'].items():
            if row['owner_id']==key:self.data['entries'][name]=row
        return super().resource(key,codec)


def compilation_selection(context,structure,*,native_root=False,**options):
    if native_root:
        data,files=bootstrap_context.root_context_inputs(structure['data'],context.image[context.root],
            context.request['platform'],structure['files'],with_dependencies=True)
        structure=dict(structure,data=data,files=files)
    return Selection(context,structure,context_root=native_root,**options)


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
    compiled=ibcmd_backend.read_records(candidate,{key})[key]
    final=standalone_exchange.install(compiled,proof)
    old=source.get(key)
    if old is not None and standalone_exchange.contents(old)==standalone_exchange.contents(final):final=old
    standalone_exchange.verify(final,proof)
    if final==compiled:return candidate
    installed=candidate.with_name('compiled-standalone.cf')
    ibcmd_backend.replace_records(candidate,installed,{key:final},expected_source=names)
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
        docs[0][14],_=partial_dependencies.reconcile_opaque_root_links(context.data,state,context.objects,context.rows,
            root,body,links,None,context.frozen,read_source=context.read,ensure_declaration=context.declaration)
    entry=native_content.compiled_stream_updates(docs,frame.saved,body,root,updates)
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
    if plan.get('standalone_exchange'):candidates.discard(context.root)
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
    retired=object_resources.retired_identities(source_records,target_records,removed)
    affected=set(object_resources.retargeted_metadata(source_records,target_records,reorders,
        context.read,retired=retired))
    streams=object_resources.retargeted(source_records,target_records,entries,resources['whole'],
        context.read,retired=retired)
    if retired:
        affected.update(key for key in reorders if retired & native.metadata_relations(context.objects[key][0][14]).keys())
    values=predefined_rebinding.proof(source_records,target_records,entries,files,reorders,context.read)
    affected.update(values.get('bodies',{}))
    affected.update(entries[key]['owner_id'] for key in set(streams)|values.get('streams',{}).keys())
    return affected & reorders.keys()


def prepare(request,*,fetcher=None):
    import object_commit
    if not request['sources'].get('context'):raise object_bootstrap.ContextRequired('Stored lifecycle requires coherent metadata context')
    input_directory=Path(request['directory']);working=input_directory
    working_snapshot=partial.scan(input_directory);snapshot=working_snapshot;oid=request['object_id']
    with tempfile.TemporaryDirectory(prefix='crs-object-lifecycle-') as temporary:
        work=Path(temporary);context=object_bootstrap.Context(request,oid,None,None,work/'source',fetcher)
        control=partial_resource_files.ROOT_RESOURCE_PLAN
        context.load(oid)
        # Verify the caller's selected expected version and descriptor against
        # the actual snapshot, even when none of its old streams are needed.
        object_commit.source(dict(request,sources=context.sources()),complete=False)
        competing=set()
        if oid==context.root:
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
        try:
            context.declaration(oid)
        except object_xml_changes.ExportUnavailable as error:
            if competing:raise ValueError('Root resource has competing local changes: '+', '.join(sorted(competing))) from error
            if oid!=context.root or snapshot.keys()!={control}:raise
            return remove_opaque_root_resources(request,context,working,snapshot)
        import metadata_overlay
        root_removed={}
        if control in snapshot:
            root_removed=root_resource_removals(context,snapshot,working)
            excluded={control}|{name for key in root_removed for name in context.data['entries'][key]['outputs']}
            snapshot={name:row for name,row in snapshot.items() if name not in excluded}
            if 'Configuration.xml' not in snapshot:
                working=work/'root-removal-input'
                partial.copy_files(input_directory,working,snapshot)
                declaration={'Configuration.xml':context.data['files']['Configuration.xml']}
                partial.copy_files(context.frozen,working,declaration)
                snapshot.update(declaration)
        else:
            overlaid=metadata_overlay.prepare(request,context,working,snapshot,work)
            if overlaid is not None:return overlaid
        existing={oid};definitions={}
        for name in snapshot:
            if not name.endswith('.xml'):continue
            raw=(working/name).read_bytes();xml_compare.document(raw.decode('utf-8-sig'))
            root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
            if root.tag==partial.export.Q+'MetaDataObject' and len(root)==1 and root[0].get('uuid') in context.objects:
                key=root[0].get('uuid');existing.add(key)
                definitions[key]=dict(id=key,kind=root[0].tag.removeprefix(partial.export.Q),path=name,node=root[0])
        for owner in list(existing):
            context.declaration(owner)
        # Optional old assets must be accounted for by their native owner;
        # unmentioned resources remain version references, never deletions.
        resources=object_resources.plan(context,definitions,snapshot)
        resources['retired'].update(root_removed)
        for owner in existing:
            keys={key for key in resources['requested'] if key in context.rows[owner]['externals']}
            if keys:object_resources.read_source(context,owner,keys)
        replaced=object_resources.replaced_files(context,resources,definitions)
        replaced.update(name for key in resources['retired'] for name in context.data['entries'][key]['outputs'])
        retired_files=object_resources.verify_retired_files(context.data,resources,context.frozen,working,snapshot)
        retired_files.update(object_resources.replaced_representation_files(context.data,resources,resources['replacements'],context.frozen,working,snapshot))
        resource_moves=object_resources.relocated_files(context.data,resources)
        structure=partial_structure.discover(context.data,context.frozen,working,snapshot,include_content=True,
            resource_files=resources['files'],replaced_files=replaced,excluded_files=retired_files,renamed_files=resource_moves)
        if structure is None:raise ValueError('Addressed preparation needs a whole source owner declaration')
        plan=structure['plan'];selected=set(plan['object_ids']);new=set(plan['new_ids']);removed=set(plan['removed_ids'])
        if oid not in selected or any(key not in context.objects and key not in new for key in selected):
            raise ValueError('Addressed lifecycle must include its selected source owner')
        if not new and not removed and not plan.get('relocated_objects') and all(
                object_resources.source_equal(context,resources,name,raw)
                for name,raw in structure['files'].items()) and not (replaced-structure['files'].keys()):
            if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
            return dict(has_changes=False,source_files={name:(context.frozen/name).read_bytes() for name in structure['files'] if name in context.data['files']},
                target_files=structure['files'],review=dict(has_changes=False,changed_files=[],deleted_files=[],diff='',
                    complete_cf_required=False,captured=False,committed=False))
        exchange=standalone_plan(context,structure,resources)
        if exchange:plan['standalone_exchange']=exchange
        preserved_children=selected-new-set(plan['owner_ids'])-set(plan.get('relocated_objects',{}))
        preserved_classes=bootstrap_context.unchanged_classes(context.data,context.frozen,structure,selected-new-preserved_children)
        native_root=False
        try:
            context.declaration(context.root)
        except object_xml_changes.ExportUnavailable:
            if context.root in selected:raise
            native_root=True
        selection=compilation_selection(context,structure,native_root=native_root,
            preserve_children=preserved_children,preserve_classes=preserved_classes)
        form_context={}
        for key in selected-new:
            definition=structure['data']['objects'][key]['definition']
            if definition['kind'] not in ('Form','CommonForm'):continue
            path=definition['path'][:-4]+'/Ext/Form.xml'
            if path in structure['files']:continue
            if definition['path']!=context.data['objects'][key]['definition']['path']:
                raise ValueError('Materialize the whole renamed form layout: '+path)
            selection.resource(key,'ManagedForm')
            form_context[key]=selection.resource_files[path].decode('utf-8-sig')
        selection.closure()
        files=selection.files()
        clearing=object_resources.clear_intents(resources,structure['files'])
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
        directory=work/'compiled-source';write_files(directory,files,exclusive=True)
        candidate=work/'compiled.cf'
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=request['executable']),compiler_timeout_seconds=request.get('compiler_timeout_seconds')),base_free=True) as compiler:
            compiler.execute('cf','bootstrap',directory,candidate,'--platform',request['platform'],'--base-free')
        names,_=ibcmd_backend.record_fingerprints(candidate)
        if exchange and not exchange.get('retained'):
            candidate=install_standalone(candidate,names,exchange,context.image)
        required=(selection.used-new)|removed|{context.root}
        declaration_ids=required-{context.root} if native_root else required
        for key in declaration_ids:context.declaration(key)
        source_records={key:lifecycle.record(context.data,key,context.frozen) for key in declaration_ids}
        target_records={key:dict(row) for key,row in source_records.items() if key not in removed}
        for key in selected:
            row=structure['data']['objects'][key];definition=row['definition'];name=definition['path']
            node=partial.metadata(working/name,key)
            target_records[key]=dict(id=key,kind=definition['kind'],name=definition['name'],path=name,parent_id=row['parent_id'],node=node,
                xml=structure['files'][name].decode('utf-8-sig'))
        changed_resources=object_resources.changed(context,resources,structure)
        reorders=reordered_owners(context,structure,resources,changed_resources)
        if reorders:
            for key in dependent_reorders(context,reorders,source_records,target_records,resources,structure['files'],removed):
                del reorders[key]
        # Strong source links can name a type which disappeared from target XML.
        # Bind those real declarations too, so removing/changing a reference
        # can retire its previous managed relation instead of preserving it as
        # opaque merely because target compilation no longer needs the owner.
        supplemental=set();source_common=set()
        for key in selected-new-reorders.keys():
            linked={oid for oid,flag in native.metadata_relations(context.objects[key][0][14]).items()
                if flag==1 and oid in context.objects and not (context.rows[oid]['parent_id']==key
                    and (key in preserved_children or context.rows[oid]['class_id'] in preserved_classes.get(key,())))}
            linked.update(context.source_dependencies.get(key,()))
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
            context.declaration(key)
            source_records[key]=lifecycle.record(context.data,key,context.frozen)
            target_records.setdefault(key,dict(source_records[key]))
        required.update(supplemental)
        identities={identity:key for key in selected for identity in (key,*compiled_graph.features(target_records[key]))}
        owned={name:identities[name.split('.',1)[0]] for name in names if name.split('.',1)[0] in identities}
        edited={name for name,raw in structure['files'].items() if name not in context.data['files'] or repository_cache.digest(raw)!=context.data['files'][name]['sha256']}
        retargeted=object_resources.retargeted(source_records,target_records,context.data['entries'],resources['whole'],context.read,removed)
        retargeted_bodies=object_resources.retargeted_metadata(source_records,target_records,selected-new,context.read,removed)
        value_proof=predefined_rebinding.proof(source_records,target_records,context.data['entries'],structure['files'],selected-new,context.read)
        changed_resources.update(value_proof.get('streams',{}))
        changed_resources.update(retargeted)
        if exchange and exchange.get('retained') and exchange['key'] in changed_resources:
            raise ValueError('Unverified standalone layout cannot change native references')
        wanted=selected|{name for name,key in owned.items() if key in new}
        wanted.update(changed_resources & names.keys())
        wanted.update(name for name,row in structure['data']['entries'].items() if name not in resources['requested'] and row['owner_id'] in selected and edited & set(row['outputs']))
        wanted.difference_update(clearing)
        preserved_bodies=partial_compilation.unchanged_metadata(context.data,context.frozen,structure['files'],selected-new)-set(plan['owner_ids'])-retargeted_bodies.keys()-value_proof.get('bodies',{}).keys()
        compiled=ibcmd_backend.read_records(candidate,wanted-preserved_bodies)
        compiled.update(context.read(preserved_bodies))
        preserved_collections={}
        for key,orders in reorders.items():
            kind=target_records[key]['kind'];children=dict(metadata_context.children(context.objects[key][0]))
            compiled[key]=native_collections.reorder(context.image[key],compiled[key],key,kind,request['platform'],children,orders)
        for key in sorted((preserved_children|preserved_classes.keys())-preserved_bodies-reorders.keys()):
            children={oid:row['class_id'] for oid,row in context.rows.items() if row['parent_id']==key}
            compiled[key],preserved_collections[key]=native_collections.preserve(context.image[key],compiled[key],key,
                structure['data']['objects'][key]['definition']['kind'],request['platform'],children,classes=preserved_classes.get(key))
        before=context.read(required);after={key:raw for key,raw in before.items() if key not in removed};after.update(compiled)
        dropped={name for name in resources['whole'] & changed_resources if (name not in names or name in clearing) and name in context.image}|resources['retired'].keys()
        changed=set(dropped)
        for name,raw in compiled.items():
            if owned[name] not in new:
                source=context.read({name})[name] if name in context.data['entries'] else None
                if raw!=source:changed.add(name)
        for name in dropped:after.pop(name,None)
        for name in changed:
            if name not in context.data['entries']:
                context.data['entries'][name]=dict(owner_id=owned[name],outputs=[path for path,row in resources['files'].items() if name in row['streams']])
        source_assets_map=native_streams.asset_owners(source_records)
        for key in selected-new:
            roles=native_streams.roles(source_records[key]['kind'],key,context.rows[key]['externals'],source_assets_map)
            needed={name for name,role in roles.items() if role in native_streams.STRUCTURED_ROLES}
            needed.update(name for name in changed if name!=key and context.data['entries'][name]['owner_id']==key and name in context.rows[key]['externals'])
            before.update(context.read(needed));after.update({name:compiled.get(name,context.image[name]) for name in needed if name not in dropped})
        submitted=work/'submitted';write_files(submitted,structure['files'],exclusive=True)
        source_names={name for name in context.data['files']
            if name in snapshot or name in replaced or name in plan.get('renamed_paths',{}) or removed & set(context.data['files'][name]['owner_ids'])}
        difference=''
        for name in sorted(edited|(source_names-structure['files'].keys())):
            old=context.frozen/name;left=old.read_bytes() if old.is_file() else b'';right=structure['files'].get(name,b'')
            try:difference+=object_changes.text_diff(left.decode('utf-8-sig'),right.decode('utf-8-sig'),name)
            except UnicodeDecodeError:difference+='Binary file '+name+' changed\n'
        (work/'changes.diff').write_text(difference,encoding='utf-8')
        review=dict(plan,addressed=True,repository_id=request['sources']['repository_id'],changed_records=sorted(changed),
            added_records=sorted(name for name,key in owned.items() if key in new),compiled_cf_sha256=limits.file_digest(candidate),
            diff_sha256=limits.file_digest(work/'changes.diff'))
        references=dict(sorted(selection.common_references.bindings.items()))
        if references:
            review['common_attribute_references']=references
            common_attribute_context.verify_current(review,context.objects,context.root)
        if retargeted:review['retargeted_streams']=retargeted
        if retargeted_bodies:review['retargeted_bodies']=retargeted_bodies
        if value_proof:review['retargeted_values']=value_proof
        if root_removed:
            review['root_resource_removals']={row['path']:context.rows[context.root]['externals'][key] for key,row in root_removed.items()}
        options=dict(request,context=context.supplied['context'],snapshots=context.encoded,repository=request['sources']['repository'],
            repository_version=request['sources']['repository_version'],compilation_directory=str(work),review_sha256=repository_cache.digest(json.dumps(review,sort_keys=True).encode()),
            _source_descriptors={oid:request['sources']['description']},_form_context=form_context)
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
            sources=target_sources(projected,preview_image)
            for key in selected:
                keys=({name for name in owned if owned[name]==key and name!=key} if key in new else
                    {name for name,row in structure['data']['entries'].items() if name!=key and row['owner_id']==key
                     and set(row['outputs']) & set(structure['files'])})
                keys.update(name for name in resources['requested'] if name in preview_image and owned.get(name)==key)
                keys.difference_update(dropped)
                def inverse(files,names):
                    checked=compilation_selection(context,dict(structure,files={**structure['files'],**files}),native_root=native_root,
                        preserve_children=preserved_children,preserve_classes=preserved_classes)
                    checked.resource_files.update(selection.resource_files)
                    object_resources.verify_source(context,key,files,names,selection=checked,image=preview_image)
                rendered=object_xml_changes.export(Path(request['executable']),request['platform'],sources,key,work/('verify-'+key),
                    selected_assets=keys,verify_form_owner=True,diagnostic_verifier=inverse)
                if any(file_owner(name) is None for name in rendered):raise ValueError('Unowned addressed lifecycle compiler output')
                rendered={name:raw for name,raw in rendered.items() if file_owner(name)==key}
                expected={name:raw for name,raw in structure['files'].items() if plan['submitted_files'][name]['owner_ids']==[key]}
                if exchange and standalone_exchange.PATH in expected:
                    name=standalone_exchange.PATH
                    standalone_exchange.verify(preview_image[exchange['key']],exchange)
                    expected[name]=standalone_exchange.project(expected[name],exchange)
                rendered,admitted=object_resources.normalize_empty_exports(inverse_resources,expected,rendered,preview_image,target_records)
                empty_exports.extend(admitted)
                if set(rendered)!=set(expected) or any(not xml_compare.file_equal(name,raw,rendered.get(name)) for name,raw in expected.items()):
                    difference_names=sorted(name for name in rendered.keys()|expected.keys() if not xml_compare.file_equal(name,expected.get(name),rendered.get(name)))
                    raise ValueError('Addressed lifecycle reverse export differs from whole target files: '+', '.join(difference_names))
        binding_data=context.data
        if native_root:
            rows=dict(context.data['objects'])
            rows[context.root]=dict(rows[context.root],definition=None)
            binding_data=dict(context.data,objects=rows)
        state=dict(root_id=context.root,objects=context.rows,platform=request['platform'])
        dto=lifecycle.bind_compiled(options,review,binding_data,state,context.rows,context.objects,context.frames,
            source_records,target_records,before,after,structure,context.encoded,required,None,context.folder,
            read_source=context.read,ensure_declaration=context.declaration,on_projected=verify_projected,reorders=reorders)
        if partial.scan(input_directory)!=working_snapshot:raise ValueError('Addressed lifecycle inputs changed during preparation')
        original={name:(context.frozen/name).read_bytes() for name in source_names}
        dto['review'].update(diff=difference,changed_files=sorted(edited),deleted_files=sorted(name for name in original if name not in structure['files']),
            compiler='ibcmd-bootstrap-addressed-lifecycle',complete_cf_required=False,
            preserved_body_ids=sorted(preserved_bodies),
            omitted_empty_files=sorted(empty_exports),
            compilation_context=dict(object_ids=sorted(selection.used),body_ids=sorted(context.frames),stream_names=sorted(set(context.image)-context.objects.keys()),
                preserved_children=sorted(preserved_children),preserved_classes=preserved_classes,native_collections=preserved_collections))
        if references:dto['review']['compilation_context']['common_attribute_references']=references
        if native_root:dto['review']['compilation_context']['native_root']=True
        if root_removed:dto['review']['root_resource_removals']=review['root_resource_removals']
        dto.update(source_files=original,target_files=structure['files'])
        return dto
