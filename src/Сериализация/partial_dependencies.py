"""Reuse compiled dependency rules over a verified partial declaration closure.

Only participating declarations and native records are read. Complete stored
children come from the coherent repository context; unavailable XML is never
fabricated, and opaque companions cannot justify removing an old dependency.
"""
from pathlib import Path
import copy

import compiled_dependencies as dependencies
import compiled_graph
import compiled_metadata
import common_attribute_references
import common_form_attributes
import form_attribute_types
import form_reference_paths
import ibcmd_backend
import metadata_type_references
import metadata_type_sets
import metadata_references
import metadata_identifiers
import metadata_structure
import native_form_bindings
import native_form_reader
import native_metadata as native
import native_streams
import partial_baseline
import partial_compilation
import xml_namespaces
import xml_type_text


def type_names(text):
    if not isinstance(text,str) or len(text.encode('utf-8'))>native.MAX_BYTES or '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Invalid partial reference XML')
    root,scopes=xml_namespaces.parse(text);result=set()
    for node in root.iter():
        if node.tag in (xml_type_text.Q+'Type',xml_type_text.Q+'TypeSet'):
            value=metadata_type_references.declared_type(node,scopes)
            if value is not None:result.add(value)
    return result


def reconcile_opaque_root_links(data,state,objects,rows,root,body,links,source,frozen,*,projected=None,opaque_generated=None,
                                read_source=None,ensure_declaration=None):
    """Modify only dependencies witnessed in the changed native resources."""
    from native_resource_references import READERS, references

    previous=native.metadata_relations(objects[root][0][14])
    if read_source is None:read_source=lambda names:ibcmd_backend.read_records(source,names)
    features={native.val(value):oid for oid,docs in objects.items() for value in docs[0][13][1:]}
    final=objects if projected is None else projected
    for oid,docs in final.items():
        for value in docs[0][13][1:]:
            key=native.val(value)
            if features.setdefault(key,oid)!=oid:raise ValueError('Conflicting feature owner in configuration resource graph')

    def owner(value):
        return value if value in objects or value in final or features.get(value)==root else features.get(value)

    def verify_owner(value):
        oid=features.get(value,value)
        if oid not in objects and oid in final:return oid
        if oid not in rows or rows[oid]!=state['objects'].get(oid):
            raise ValueError('Configuration resource dependency differs from current native context: '+value)
        return oid

    original=set().union(*(before for before,_ in links.values()))
    updated=set().union(*(after for _,after in links.values()))
    if any(owner(value) is None and previous.get(value)==0 for value in original-updated):
        raise ValueError('Removed configuration resource dependency cannot be bound to an owner')
    retained={owner(value) for value in updated}
    removed={owner(value) for value in original}-retained
    pending={value for value in removed if previous.get(value)==0}
    result=dict(previous);dependencies=set()
    for value in sorted(updated-original):
        target=owner(value)
        if target is None or target==root:
            raise ValueError('Unknown configuration resource dependency: '+value)
        verified=verify_owner(target)
        if verified not in final:raise ValueError('Configuration resource references a removed object: '+value)
        dependencies.add(verified)
        result.setdefault(target,0)

    if pending:
        retained_ids=updated|compiled_graph.atoms(native.Parser(body.decode('utf-8-sig')).documents())
        pending.difference_update(owner(value) for value in retained_ids)
        streams=set(state['objects'][root]['externals'])-links.keys()
        assets={key:dict(kind='Configuration',object_id=root) for key in native_streams.identities(objects[root][0])}
        roles=native_streams.roles('Configuration',root,streams,assets)
        structured={key for key in streams if roles[key] in READERS}
        if pending and structured:
            for key,raw in read_source(structured).items():
                retained_ids.update(references(roles[key],raw))
            pending.difference_update(owner(value) for value in retained_ids)
        if pending:
            verified_codecs={'Module','Picture','Help','ClientApplicationInterface'}
            routes=native_streams.routes('Configuration')
            for key in sorted(streams-structured):
                route=routes.get('.'+key.partition('.')[2],{})
                if route.get('codec') not in verified_codecs and route.get('role')!='MobileClientSignature':
                    raise ValueError('Cannot verify removed configuration dependency through native stream: '+key)
        for value in sorted(pending):
            oid=verify_owner(value);dependencies.add(oid)
            if oid!=root:
                definition=data['objects'][oid]['definition']
                if definition is None:
                    if oid in final or oid not in (opaque_generated or {}):
                        raise ValueError('Removed configuration dependency needs a verified target: '+oid)
                    generated=opaque_generated[oid]
                else:
                    if ensure_declaration is not None:ensure_declaration(oid)
                    path=definition['path']
                    node=partial_baseline.metadata(partial_compilation.frozen_file(frozen,path,data['files'][path]),oid)
                    generated=compiled_graph.generated(dict(id=oid,node=node))
                if generated:
                    target=read_source({oid})[oid]
                    target_atoms=compiled_graph.atoms(native.Parser(target.decode('utf-8-sig')).documents())
                    if not set(generated)<=target_atoms:raise ValueError('Configuration dependency target type identifiers differ: '+oid)
                    if retained_ids.intersection(generated):continue
            result.pop(value)
    relation=[native.atom(len(result))]+[native.atom(value) for value in result]+[native.atom(flag) for flag in result.values()]
    return relation,dependencies


def reconcile(request,review,data,state,objects,rows,frames,changed,source,folder,*,feature_updates=None,
              read_source=None,read_target=None,ensure_declaration=None):
    directory=Path(request['compilation_directory']);submitted=directory/'submitted'
    if not isinstance(review.get('submitted_files'),dict):
        raise ValueError('Partial reference changes require graph declarations from a current whole-file compilation')
    declarations={};targets={};texts={};used=set();frozen_declarations={}
    def frozen_declaration(oid):
        if oid not in frozen_declarations:
            name=data['objects'][oid]['definition']['path'];proof=data['files'][name]
            path=partial_compilation.frozen_file(folder/'xml',name,proof)
            frozen_declarations[oid]=partial_baseline.metadata(path,oid,proof['sha256']),path.read_bytes()
        return frozen_declarations[oid]

    def load(oid,required=True):
        if oid in declarations:return True
        definition=data['objects'].get(oid,{}).get('definition')
        if not required and (definition is None or definition['path'] not in data['files']):return False
        if ensure_declaration is not None:ensure_declaration(oid)
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is None:
            if required:raise ValueError('Referenced partial object has no verified XML declaration: '+oid)
            return False
        if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Referenced object version differs from partial source: '+oid)
        name=definition['path'];old,raw=frozen_declaration(oid)
        new=old;target=raw
        if oid in review['object_ids']:
            proof=review['submitted_files'].get(name)
            if proof is None:raise ValueError('Missing whole target declaration for reference reconciliation')
            path=partial_compilation.frozen_file(submitted,name,proof);target=path.read_bytes()
            new=partial_baseline.metadata(path,oid,proof['sha256'])
            partial_compilation.inline_changes(old,new)
        common=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,parent_id=state['objects'][oid]['parent_id'])
        declarations[oid]=dict(common,node=old,xml=raw.decode('utf-8-sig'))
        targets[oid]=dict(common,node=new,xml=target.decode('utf-8-sig'))
        texts[oid]=(declarations[oid]['xml'],targets[oid]['xml']);used.add(oid)
        return True
    features={}
    for oid,docs in objects.items():
        for value in docs[0][13][1:]:
            key=native.val(value)
            if key in features and features[key]!=oid:raise ValueError('Ambiguous context feature owner')
            features[key]=oid
    aliases=set();named=set();structured={};opaque=set();forms={};common_names=set()
    def declared(text):
        aliases.update(type_names(text))
        named.update((metadata_identifiers.class_id('Constant'),name) for name in form_attribute_types.constant_names(text))
        named.update((metadata_identifiers.class_id(kind),name) for kind,name in form_attribute_types.dynamic_table_context(text))
        for value in metadata_references.required(text):
            kind,name,_,_=metadata_references.reference_name(value)
            if kind:named.add((metadata_identifiers.class_id(kind),name))
    for oid,names in changed.items():
        load(oid)
        # Existing weak links provide source declarations even after removing
        # the last XML type. Unknown opaque links remain unmodified.
        for value,flag in native.metadata_relations(frames[oid].metadata[14]).items():
            if flag==0 and value in data['objects'] and rows.get(value)==state['objects'].get(value):load(value,required=False)
        for text in texts[oid]:declared(text)
        streams=state['objects'][oid]['externals']
        assets=native_streams.asset_owners(declarations)
        roles=native_streams.roles(declarations[oid]['kind'],oid,streams,assets)
        structured[oid]={name for name,role in roles.items() if role in native_streams.STRUCTURED_ROLES
                         or declarations[oid]['kind']=='ChartOfCalculationTypes' and name==oid+'.2'}
        if any(role=='opaque' for role in roles.values()):opaque.add(oid)
        for name in structured[oid]:
            for entry in data['entries'][name]['outputs']:
                if not entry.endswith('.xml'):continue
                old=partial_compilation.frozen_file(folder/'xml',entry,data['files'][entry]).read_bytes().decode('utf-8-sig')
                target=old
                if entry in review['submitted_files']:
                    target=partial_compilation.frozen_file(submitted,entry,review['submitted_files'][entry]).read_bytes().decode('utf-8-sig')
                declared(old);declared(target)
                if roles[name]=='managed-form' and entry.endswith('/Ext/Form.xml'):
                    forms[oid]=(name,old,target)
                    common_names.update(common_form_attributes.candidate_names(old))
                    common_names.update(common_form_attributes.candidate_names(target))
                    parent=declarations[oid]['parent_id']
                    if declarations[oid]['kind']!='CommonForm':load(parent,required=False)
    # Find aliases by names in the authoritative coverage, then require the
    # exact GeneratedType declaration. No class-specific type-writing rules.
    by_name={}
    for oid,row in data['objects'].items():
        if row['definition']:by_name.setdefault(row['definition']['name'],set()).add(oid)
    for cls,name in named:
        matches=[oid for oid in by_name.get(name,()) if data['objects'][oid]['class_id']==cls]
        if len(matches)!=1:raise ValueError('Missing or ambiguous partial design-time reference: '+name)
        load(matches[0])
    for name in common_names:
        for oid in by_name.get(name,()):
            if data['objects'][oid]['class_id']==common_form_attributes.CLASS:
                load(oid)
    native_group_root=None
    for alias in sorted(aliases):
        if alias in metadata_type_sets.profile():
            if metadata_type_sets.groups()[alias] is None:continue
            root=state['root_id']
            if data['objects'][root]['definition'] is None:
                if rows.get(root)!=state['objects'].get(root):
                    raise ValueError('Native type-group root version differs from partial source')
                native_group_root=root
                used.add(root)
            else:load(root)
            continue
        candidates=set().union(*(by_name.get(part,set()) for part in alias.partition(':')[2].split('.')[1:]))
        found=[]
        for oid in sorted(candidates):
            load(oid)
            name=data['objects'][oid]['definition']['path']
            node=partial_baseline.metadata(partial_compilation.frozen_file(folder/'xml',name,data['files'][name]),oid)
            if any(item.get('name')==alias[4:] for item in node.iter(compiled_graph.XR+'GeneratedType')):
                load(oid);found.append(oid)
        if len(found)!=1:raise ValueError('Missing or ambiguous partial generated type declaration: '+alias)
    all_streams={name for names in structured.values() for name in names}
    source_read=read_source or (lambda names:ibcmd_backend.read_records(source,names))
    target_read=read_target or (lambda names:ibcmd_backend.read_records(directory/'compiled.cf',names))
    left=source_read(set(changed)|all_streams)
    right=target_read(set(changed)|all_streams)
    for oid in changed:
        documents=[native.Parser(image[oid].decode('utf-8-sig')).documents() for image in (left,right)]
        counts=[compiled_metadata.guid_counts(tree) for tree in documents]
        values={value for value in counts[0].keys()|counts[1].keys() if counts[0].get(value,0)!=counts[1].get(value,0)}
        kind=declarations[oid]['kind'];assets={**native_streams.named_style_owners(data['objects'],state['root_id']),**native_streams.asset_owners(declarations)}
        direct=set()
        if kind=='CommonAttribute':
            direct=set().union(*(common_attribute_references.roles(tree).keys() for tree in documents))
        unchanged=set()
        if structured[oid]:
            import external_dependencies
            references=[external_dependencies.stream_references(kind,oid,image[oid],{name:image[name] for name in structured[oid]},assets) for image in (left,right)]
            values.update(references[0]^references[1]);unchanged=references[0]&references[1]
        for value in values:
            owner=value if value in data['objects'] else features.get(value)
            if owner in direct and data['objects'][owner]['definition'] is None:
                if rows.get(owner)!=state['objects'].get(owner):
                    raise ValueError('Referenced common attribute target differs from partial source: '+owner)
                used.add(owner)
            elif owner is not None:load(owner)
        for value in unchanged:
            owner=value if value in data['objects'] else features.get(value)
            if owner is not None and rows.get(owner)==state['objects'].get(owner):load(owner,required=False)
    attributes={oid for oid in changed if declarations[oid]['kind']=='CommonAttribute'}
    availability=common_form_attributes.changed_rules(left,right,attributes)
    watchers=common_form_attributes.retained_watchers(objects,availability,forms)
    for stream in watchers:
        oid=stream.partition('.')[0]
        if rows.get(oid)!=state['objects'].get(oid):
            raise ValueError('Dependent form version differs from partial source: '+oid)
        used.add(oid)
    retained=target_read(watchers.keys()) if watchers else {}

    def candidate_declaration(oid):
        if oid in targets:return targets[oid]['node']
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is not None and definition['path'] in data['files']:return frozen_declaration(oid)[0]
        return None

    for oid in common_form_attributes.retained_owners(retained,watchers,objects,candidate_declaration):load(oid)
    if any(row['kind']=='CommonAttribute' for row in declarations.values()):
        root=state['root_id']
        if not load(root,required=False):
            if rows.get(root)!=state['objects'].get(root):
                raise ValueError('Common attribute root version differs from partial source')
            native_group_root=root
            used.add(root)
    missing=set(declarations)-left.keys()
    if native_group_root is not None and native_group_root not in left:missing.add(native_group_root)
    left.update(source_read(missing));right.update(target_read(missing))
    if native_group_root is not None and left[native_group_root]!=right[native_group_root]:
        raise ValueError('Partial compiler changed the native type-group root')
    for oid in used:
        if rows[oid]!=state['objects'][oid]:raise ValueError('Referenced partial source changed: '+oid)
    target_context=dict(objects)
    for oid,values in (feature_updates or {}).items():
        target_context[oid]=copy.deepcopy(objects[oid])
        target_context[oid][0][13]=[native.atom(len(values))]+[native.atom(value) for value in values]
    if forms:
        def discover(records,image,read,context):
            index=compiled_graph.TypeIndex(records,image,review['platform'],context=context,native_group_root=native_group_root)

            def lookup(owner,type_id):
                matches=[]
                for oid in native.metadata_relations(context[owner][0][14]):
                    definition=data['objects'].get(oid,{}).get('definition')
                    if definition is None or definition['path'] not in data['files']:continue
                    kind=metadata_structure.profile(definition['kind'])['runtime_name']
                    if kind not in native_form_bindings.owners():continue
                    alias=form_reference_paths.reference_alias(kind,definition['name'])
                    node,_=frozen_declaration(oid)
                    if any(item.get('name')==alias[4:] and item.findtext(compiled_graph.XR+'TypeId')==type_id
                           for item in node.iter(compiled_graph.XR+'GeneratedType')):
                        matches.append(oid)
                if not matches:return None
                if len(matches)!=1:raise ValueError('Ambiguous partial form reference type: '+type_id)
                oid=matches[0];load(oid)
                if oid not in image:image.update(read({oid}))
                candidate=compiled_graph.TypeIndex({oid:records[oid]},image,review['platform'],context=context)
                record=records[oid]
                if candidate.reference(form_reference_paths.reference_alias(record['kind'],record['name']))!=(type_id,oid):
                    raise ValueError('Partial form reference type changed: '+type_id)
                return oid,form_reference_paths.Resolver(candidate).fields(oid)

            resolver=form_reference_paths.Resolver(index,lookup=lookup)
            for oid,(stream,_,_) in forms.items():
                parent=records[oid]['parent_id']
                resolver.bound_links(native_form_reader.bundle(image[stream]),parent)

        discover(declarations,left,source_read,objects)
        right.update(target_read(set(declarations)-right.keys()))
        discover(targets,right,target_read,target_context)
        left.update(source_read(set(declarations)-left.keys()))
    source_index=compiled_graph.TypeIndex(declarations,left,review['platform'],context=objects,native_group_root=native_group_root)
    target_index=compiled_graph.TypeIndex(targets,right,review['platform'],context=target_context,native_group_root=native_group_root)
    common_form_attributes.verify_retained(target_index,retained,watchers)
    options=dict(_source_types=source_index,_compiled_types=target_index)
    result={}
    for oid in changed:
        old_facts=source_index.facts(oid);new_facts=target_index.facts(oid)
        if set(old_facts.features)!={native.val(value) for value in frames[oid].metadata[13][1:]}:raise ValueError('Partial reference features differ from repository context')
        dependencies.validate_surviving_types(declarations[oid],targets[oid])
        taken=set(objects)|set(features)|set(source_index.owners)|set(compiled_metadata.guid_counts(native.Parser(left[oid].decode('utf-8-sig')).documents()))
        taken.update(native.val(docs[0][2]) for docs in objects.values())
        if (set(new_facts.features)-set(old_facts.features))&taken:raise ValueError('New partial feature collides with an existing identity')
        if declarations[oid]['kind']=='Configuration':
            counts=[+dependencies.without_collections(compiled_metadata.guid_counts(native.Parser(image[oid].decode('utf-8-sig')).documents()),index.facts(oid).children)
                    for image,index in ((left,source_index),(right,target_index))]
            dependencies.validate_reference_changes(source_index,target_index,counts[0],counts[1],oid)
        old=native.metadata_relations(frames[oid].metadata[14]);xml=targets[oid]['xml']
        if oid in forms:
            stream,source_index.inventory[oid]['xml'],xml=forms[oid]
            parent=targets[oid]['parent_id']
            kind='CommonForm' if targets[oid]['kind']=='CommonForm' else targets[oid]['kind'].removesuffix('Form')
            if kind in native_form_bindings.owners() and parent in targets:
                owner=native.Parser(right[parent].decode('utf-8-sig')).documents()[0]
                compiled_metadata.validate_form_paths(xml,owner,kind,index=target_index,parent=parent,
                                                       native_form=native_form_reader.interface(right[stream]))
            elif kind=='CommonForm' and '[' in xml:
                compiled_metadata.verify_indexed_paths(xml,native_form_reader.interface(right[stream]),target_index)
        relation=dependencies.reconcile(options,dict(object_id=oid,object_xml=xml),right[oid],right,old,left[oid],left)
        if oid in opaque and old.keys()-native.metadata_relations(relation).keys():
            raise ValueError('Cannot remove partial dependencies while an opaque companion is unverified: '+oid)
        result[oid]=relation
    removed=set()
    for oid in feature_updates or {}:
        deleted=set(source_index.facts(oid).features)-set(target_index.facts(oid).features)
        removed.update(deleted)
        for feature,values in dependencies.generated_owners(declarations[oid]).items():
            if feature in deleted:removed.update(values)
    if removed:
        check_inline_deletions(source,data,state,rows,objects,right,result,changed,removed,folder,
            read_source=source_read,ensure_declaration=ensure_declaration,target_owners=native_streams.assets(target_index))
    return result,sorted(used-set(changed))


def check_inline_deletions(source,data,state,rows,objects,after,relations,changed,removed,folder,*,affected=None,
                           read_source=None,ensure_declaration=None,target_owners=None,verify_all_bodies=False):
    """Check current retained native references, including unedited forms.

    Read only metadata and structured streams; modules, images and other
    opaque payloads are not searched as text. Stale retained watchers require
    a refreshed basis instead of validating a different server generation.
    """
    import external_dependencies
    affected=set(changed) if affected is None else set(affected);watchers=set(changed);owners={}
    for oid,docs in objects.items():
        relation=native.metadata_relations(relations.get(oid,docs[0][14]))
        if removed & relation.keys():raise ValueError('Final partial graph references deleted metadata: '+oid)
        if external_dependencies.watched(docs[0]) or affected & relation.keys():watchers.add(oid)
    for oid in watchers:
        if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Retained deletion watcher changed; refresh partial basis: '+oid)
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is not None and ensure_declaration is not None and state['objects'][oid]['externals']:ensure_declaration(oid)
        if definition is not None and definition['path'] in data['files']:
            name=definition['path'];node=partial_baseline.metadata(partial_compilation.frozen_file(folder/'xml',name,data['files'][name]),oid)
            owners[oid]=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,node=node)
    assets=native_streams.asset_owners(owners)
    assets.update(native_streams.style_reference_owners(native_streams.named_style_owners(data['objects'],state['root_id']),target_owners or {},removed))
    image={};root=state['root_id']
    if root in watchers and root not in owners and any(
            key.partition('.')[0]!=root for key in state['objects'][root]['externals']):
        from native_configuration_reader import ROOT_FEATURE_CLASS,contained_objects
        image=read_source({root}) if read_source is not None else ibcmd_backend.read_records(source,{root})
        documents=native.Parser(image[root].decode('utf-8-sig')).documents()
        common=contained_objects(documents,root,state['platform'])[ROOT_FEATURE_CLASS]
        if common not in native_streams.identities(objects[root][0]) or common in assets:
            raise ValueError('Retained configuration stream owner differs from native root')
        assets[common]=dict(kind='Configuration',object_id=root)
    structured={};wanted=set(watchers);native_features={}
    for oid in watchers:
        kind=metadata_identifiers.class_labels()[native.val(objects[oid][0][2])]
        assets.setdefault(oid,dict(kind=kind,object_id=oid))
        if oid not in owners and kind!='Configuration':
            unbound={}
            for key in state['objects'][oid]['externals']:
                prefix,dot,suffix=key.partition('.')
                if dot and prefix not in assets:unbound.setdefault(prefix,set()).add('.'+suffix)
            if unbound:
                if not unbound.keys()<=native_streams.identities(objects[oid][0]):
                    raise ValueError('Unrepresented native stream is not owned by its descriptor: '+oid)
                for prefix,suffixes in unbound.items():
                    child=native_streams.inline_unstructured_kind(kind,suffixes)
                    if child is None or any(data['entries'].get(prefix+suffix,{}).get('owner_id')!=oid for suffix in suffixes):
                        raise ValueError('Unrepresented inline stream has no verified resource route: '+prefix)
                    assets[prefix]=dict(kind=child,object_id=oid)
                native_features[oid]=set(unbound)
        roles=native_streams.roles(kind,oid,state['objects'][oid]['externals'],assets)
        structured[oid]={key for key,role in roles.items() if role in native_streams.STRUCTURED_ROLES}
        wanted.update(structured[oid])
    missing=wanted-image.keys()
    image.update(read_source(missing) if read_source is not None else ibcmd_backend.read_records(source,missing))
    for oid in watchers:
        kind=metadata_identifiers.class_labels()[native.val(objects[oid][0][2])]
        if oid in native_features or oid not in owners and not state['objects'][oid]['externals'] and kind!='Configuration':
            docs=native.Parser(image[oid].decode('utf-8-sig')).documents()
            compiled_graph.common_identity(docs,oid,native.val(objects[oid][0][9]))
            for feature in native_features.get(oid,()):
                compiled_graph.common_identity(docs,feature)
        body=after.get(oid,image[oid])
        found=compiled_graph.atoms(native.Parser(body.decode('utf-8-sig')).documents()) & removed
        if structured[oid]:
            found.update(external_dependencies.stream_references(kind,oid,body,{key:after.get(key,image[key]) for key in structured[oid]},assets)&removed)
        if found:raise ValueError('Final partial native content references deleted metadata: '+oid+'; '+','.join(sorted(found)))
    if verify_all_bodies:
        remaining=sorted(objects.keys()-watchers)
        for start in range(0,len(remaining),32):
            ids=set(remaining[start:start+32])
            for oid in ids:
                if rows.get(oid)!=state['objects'].get(oid):
                    raise ValueError('Retained deletion source changed; refresh partial basis: '+oid)
            missing=ids-after.keys()
            bodies=(read_source(missing) if read_source is not None else ibcmd_backend.read_records(source,missing)) if missing else {}
            for oid in sorted(ids):
                body=after[oid] if oid in after else bodies[oid]
                found=compiled_graph.atoms(native.Parser(body.decode('utf-8-sig')).documents())&removed
                if found:raise ValueError('Final partial native content references deleted metadata: '+oid+'; '+','.join(sorted(found)))
