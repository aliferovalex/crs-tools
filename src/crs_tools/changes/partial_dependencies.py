"""Reuse compiled dependency rules over a verified partial declaration closure.

Complete stored children come from the coherent repository context. Deletions
also inspect retained native bodies when an identity can survive outside the graph.
Unavailable XML is never fabricated.
"""
from crs_tools.storage.frozen_inputs import frozen_bytes
from contextlib import ExitStack
from pathlib import Path
import copy

from crs_tools.changes import compiled_dependencies as dependencies
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.changes import compiled_metadata
from crs_tools.compiler import common_attribute_references
from crs_tools.changes import common_form_attributes
from crs_tools.changes import form_attribute_types
from crs_tools.changes import form_reference_paths
from crs_tools.formats import cf_records
from crs_tools.changes import metadata_type_references
from crs_tools.metadata import metadata_type_sets
from crs_tools.changes import metadata_references
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata.forms import native_form_bindings
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import resource_limits as limits
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.compiler.export_xml import metadata_xml
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_type_text


def type_names(text):
    if not isinstance(text,str) or len(text.encode('utf-8'))>limits.get('export_file_bytes') or '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Invalid partial reference XML')
    root,scopes=xml_namespaces.parse(text);result=set()
    for node in root.iter():
        if node.tag in (xml_type_text.Q+'Type',xml_type_text.Q+'TypeSet'):
            value=metadata_type_references.declared_type(node,scopes)
            if value is not None:result.add(value)
    return result


def reconcile_opaque_resource_links(data,state,objects,rows,owner_id,body,links,source,frozen,*,projected=None,opaque_generated=None,
                                read_source=None,ensure_declaration=None,native_home_forms=None,
                                owner_kind='Configuration',native_generated=None):
    """Modify only dependencies witnessed in the changed native resources."""
    from crs_tools.metadata.native_resource_references import READERS, references

    previous=native.metadata_relations(objects[owner_id][0][14])
    if read_source is None:read_source=lambda names:cf_records.read_records(source,names)
    features={native.val(value):oid for oid,docs in objects.items() for value in docs[0][13][1:]}
    final=objects if projected is None else projected
    for oid,docs in final.items():
        for value in docs[0][13][1:]:
            key=native.val(value)
            if features.setdefault(key,oid)!=oid:raise ValueError('Conflicting feature owner in configuration resource graph')

    def owner(value):
        if value in objects or value in final or owner_kind=='Configuration' and features.get(value)==owner_id:return value
        return features.get(value)

    def verify_owner(value):
        oid=features.get(value,value)
        if oid not in objects and oid in final:return oid
        if oid not in rows or rows[oid]!=state['objects'].get(oid):
            raise ValueError('Configuration resource dependency differs from current native context: '+value)
        return oid

    original=set().union(*(before for before,_ in links.values()))
    updated=set().union(*(after for _,after in links.values()))
    flags={0}
    if owner_kind=='ExchangePlan':
        routes=native_streams.routes(owner_kind)
        if links and all(routes.get('.'+key.partition('.')[2],{}).get('codec')=='ExchangePlanContent' for key in links):
            flags.add(1)
    if any(owner(value) is None and previous.get(value) in flags for value in original-updated):
        raise ValueError('Removed configuration resource dependency cannot be bound to an owner')
    retained={owner(value) for value in updated}
    removed={owner(value) for value in original}-retained
    pending={value for value in removed if previous.get(value) in flags}
    if 1 in flags:
        from crs_tools.repository import metadata_context

        header=objects[owner_id][0]
        pending.difference_update({native.val(header[3]),*(child for child,_ in metadata_context.children(header))})
    result=dict(previous);dependencies=set()
    for value in sorted(updated-original):
        target=owner(value)
        if target==owner_id and owner_kind!='Configuration':continue
        if target is None or target==owner_id:
            raise ValueError('Unknown configuration resource dependency: '+value)
        verified=verify_owner(target)
        if verified not in final:raise ValueError('Configuration resource references a removed object: '+value)
        dependencies.add(verified)
        result.setdefault(target,0)

    if pending:
        retained_ids=updated|native_identity.atoms(native.Parser(body.decode('utf-8-sig')).documents())
        pending.difference_update(owner(value) for value in retained_ids)
        streams=set(state['objects'][owner_id]['externals'])-links.keys()
        assets={key:dict(kind=owner_kind,object_id=owner_id) for key in native_streams.identities(objects[owner_id][0])}
        roles=native_streams.roles(owner_kind,owner_id,streams,assets)
        structured={key for key in streams if roles[key] in READERS}
        if pending and structured:
            for key,raw in read_source(structured).items():
                retained_ids.update(references(roles[key],raw))
            pending.difference_update(owner(value) for value in retained_ids)
        if pending:
            verified_codecs={'Module','Picture','Help','ClientApplicationInterface'}
            routes=native_streams.routes(owner_kind)
            for key in sorted(streams-structured):
                route=routes.get('.'+key.partition('.')[2],{})
                if route.get('codec') not in verified_codecs and route.get('role')!='MobileClientSignature':
                    raise ValueError('Cannot verify removed configuration dependency through native stream: '+key)
        for value in sorted(pending):
            oid=verify_owner(value);dependencies.add(oid)
            if oid!=owner_id:
                definition=data['objects'][oid]['definition']
                if oid in (native_home_forms or {}):
                    generated=compiled_graph.generated(native_home_forms[oid])
                elif definition is None:
                    if oid not in final and oid in (opaque_generated or {}):
                        generated=opaque_generated[oid]
                    elif native_generated is not None:
                        generated=native_generated(oid)
                    else:
                        raise ValueError('Removed configuration dependency needs a verified target: '+oid)
                else:
                    if ensure_declaration is not None:ensure_declaration(oid)
                    path=definition['path']
                    node=metadata_xml(frozen_bytes(frozen,path,data['files'][path]),oid)
                    generated=compiled_graph.generated(dict(id=oid,node=node))
                if generated:
                    target=read_source({oid})[oid]
                    target_atoms=native_identity.atoms(native.Parser(target.decode('utf-8-sig')).documents())
                    if not set(generated)<=target_atoms:raise ValueError('Configuration dependency target type identifiers differ: '+oid)
                    if retained_ids.intersection(generated):continue
            result.pop(value)
    relation=[native.atom(len(result))]+[native.atom(value) for value in result]+[native.atom(flag) for flag in result.values()]
    return relation,dependencies


def verified_form_owners(watchers,rows,state):
    """Check dependent forms against this preparation's source snapshot."""
    owners=set()
    for stream in watchers:
        oid=stream.partition('.')[0]
        if rows.get(oid)!=state['objects'].get(oid):
            raise ValueError('Dependent form version differs from partial source: '+oid)
        owners.add(oid)
    return owners


def reconcile(request,review,data,state,objects,rows,frames,changed,source,folder,*,feature_updates=None,
              read_source=None,read_target=None,ensure_declaration=None,iter_source_bodies=None,opaque_forms=None,final_state=None,
              native_home_forms=None,opaque_templates=None):
    directory=Path(request['compilation_directory']);submitted=directory/'submitted'
    if not isinstance(review.get('submitted_files'),dict):
        raise ValueError('Partial reference changes require graph declarations from a current whole-file compilation')
    declarations={};targets={};texts={};used=set();frozen_declarations={};whole_declarations={}
    opaque_forms=opaque_forms or {}
    opaque_templates=opaque_templates or {}
    native_home_forms=native_home_forms or {}
    final_records,final_objects=final_state if final_state is not None else ({},objects)
    renamed_paths=review.get('renamed_paths',{})
    def frozen_declaration(oid):
        if oid not in frozen_declarations:
            name=data['objects'][oid]['definition']['path'];proof=data['files'][name]
            raw=frozen_bytes(folder/'xml',name,proof)
            frozen_declarations[oid]=metadata_xml(raw,oid),raw
        return frozen_declarations[oid]

    def whole_records(oid):
        if oid not in whole_declarations:
            definition=data['objects'][oid]['definition']
            name=definition['path']
            old,raw=frozen_declaration(oid)
            common=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,
                        parent_id=state['objects'][oid]['parent_id'])
            previous=dict(common,node=old,xml=raw.decode('utf-8-sig'))
            current=None
            if oid in final_objects:
                current=final_records.get(oid,previous)
                if final_state is None and oid in review['object_ids'] and name in review['submitted_files']:
                    proof=review['submitted_files'][name]
                    submitted_raw=frozen_bytes(submitted,name,proof)
                    new=metadata_xml(submitted_raw,oid)
                    current=dict(common,node=new,xml=submitted_raw.decode('utf-8-sig'))
            whole_declarations[oid]=(previous,current)
        return whole_declarations[oid]

    def load(oid,required=True):
        if oid in declarations or oid in targets:return True
        if oid in native_home_forms and oid not in opaque_forms:
            record=native_home_forms[oid]
            declarations[oid]=dict(record)
            if oid in final_objects:
                targets[oid]=dict(record)
                texts[oid]=(record['xml'],record['xml'])
            used.add(oid)
            return True
        if oid in opaque_forms or oid in opaque_templates:
            from crs_tools.exports.managed_form_export import form_declaration
            from crs_tools.runtime.platform_profiles import version_parts
            from xml.etree import ElementTree as ET

            route=(opaque_forms if oid in opaque_forms else opaque_templates)[oid]
            path=route.get('definition') or route['path'][:-len('/Ext/Form.xml')]+'.xml'
            name=native.val(frames[oid].metadata[9])
            if route['owner_id']!=oid or name!=path.split('/')[-1][:-4] or rows.get(oid)!=state['objects'].get(oid):
                raise ValueError('Opaque resource identity differs from current source: '+oid)
            dialect='2.20' if version_parts(review['platform'])[:2]<=(8,3) else '2.21'
            if oid in opaque_forms:
                raw=form_declaration(oid,name,dialect,kind=route['kind'])
            else:
                from crs_tools.compiler.export_xml import template_declaration as declaration
                raw=declaration(oid,route['kind'],name,route['template_type'],dialect)
            record=dict(id=oid,kind=route['kind'],name=name,path=path,parent_id=state['objects'][oid]['parent_id'],
                node=ET.fromstring(raw)[0],xml=raw.decode('utf-8'))
            declarations[oid]=dict(record);targets[oid]=dict(record);texts[oid]=(record['xml'],record['xml']);used.add(oid)
            return True
        if oid not in objects and oid in final_records:
            targets[oid]=dict(final_records[oid])
            return True
        definition=data['objects'].get(oid,{}).get('definition')
        if not required and (definition is None or definition['path'] not in data['files']):return False
        if ensure_declaration is not None:ensure_declaration(oid)
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is None:
            if required:raise ValueError('Referenced partial object has no verified XML declaration: '+oid)
            return False
        if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Referenced object version differs from partial source: '+oid)
        if oid in review['object_ids'] and final_state is None:
            if definition['path'] not in review['submitted_files']:
                raise ValueError('Missing whole target declaration for reference reconciliation')
        previous,current=whole_records(oid)
        if final_state is None and current is not None and current is not previous:
            compiled_metadata.inline_changes(previous['node'],current['node'])
        declarations[oid]=dict(previous)
        if current is not None:
            targets[oid]=dict(current)
            texts[oid]=(previous['xml'],current['xml'])
        used.add(oid)
        return True

    def type_candidates(oid):
        if oid in declarations or oid in targets:
            return declarations.get(oid),targets.get(oid)
        if oid not in objects:
            return None,final_records.get(oid)
        if oid in native_home_forms:
            record=native_home_forms[oid]
            return record, record if oid in final_objects else None
        if data['objects'][oid]['definition'] is not None:
            return whole_records(oid)
        return None,final_records.get(oid)
    features={}
    contexts=(objects,) if final_state is None else (objects,final_objects)
    for context in contexts:
        for oid,docs in context.items():
            for value in docs[0][13][1:]:
                key=native.val(value)
                if key in features and features[key]!=oid:raise ValueError('Ambiguous context feature owner')
                features[key]=oid
    aliases=set();ordinary_aliases=set();named=set();structured={};opaque=set();forms={};common_names=set()
    def declared(text,*,bind_native=False):
        names=type_names(text)
        aliases.update(names)
        if not bind_native:ordinary_aliases.update(names)
        named.update((metadata_identifiers.class_id('Constant'),name) for name in form_attribute_types.constant_names(text))
        named.update((metadata_identifiers.class_id(kind),name) for kind,name in form_attribute_types.dynamic_table_context(text))
        for value in metadata_references.required(text):
            kind,name,_,_=metadata_references.reference_name(value)
            if kind:named.add((metadata_identifiers.class_id(kind),name))
    verified_types=review.get('verified_return_types',{})
    if not isinstance(verified_types,dict) or verified_types.keys()-changed.keys():
        raise ValueError('Unexpected return type owners')
    for oid,names in changed.items():
        load(oid)
        if oid in verified_types:
            hints=verified_types[oid]
            if (targets[oid]['kind']!='ExternalDataSource' or not isinstance(hints,dict) or not hints
                    or any(not isinstance(alias,str) for alias in hints.values())):
                raise ValueError('Invalid verified return types')
            aliases.update(hints.values())
        # Existing weak links provide source declarations even after removing
        # the last XML type. Unknown opaque links remain unmodified.
        for value,flag in native.metadata_relations(frames[oid].metadata[14]).items():
            if flag==0 and value in data['objects'] and rows.get(value)==state['objects'].get(value):load(value,required=False)
        for text in texts[oid]:declared(text,bind_native=final_state is None)
        streams=state['objects'][oid]['externals']
        assets=native_asset_owners.asset_owners(declarations)
        roles=native_streams.roles(declarations[oid]['kind'],oid,streams,assets)
        structured[oid]={name for name,role in roles.items() if role in native_streams.STRUCTURED_ROLES
                         or declarations[oid]['kind']=='ChartOfCalculationTypes' and name==oid+'.2'}
        if any(role=='opaque' for role in roles.values()):opaque.add(oid)
        for name in structured[oid]:
            if oid in opaque_templates and roles[name]=='template-content':
                # Compound resources can introduce XML members with no old path.
                outputs=review.get('resource_entries',{}).get(name,{}).get('outputs',())
                moved={renamed_paths.get(path,path) for path in data['entries'][name]['outputs']}
                for entry in set(outputs)-moved:
                    if xml_compare.xml_source_file(entry):
                        declared(frozen_bytes(submitted,entry,review['submitted_files'][entry]).decode('utf-8-sig'))
            for entry in data['entries'][name]['outputs']:
                if not xml_compare.xml_source_file(entry):continue
                old=frozen_bytes(folder/'xml',entry,data['files'][entry]).decode('utf-8-sig')
                target=old
                target_path=renamed_paths.get(entry,entry)
                if target_path in review['submitted_files']:
                    target=frozen_bytes(submitted,target_path,review['submitted_files'][target_path]).decode('utf-8-sig')
                layout=roles[name]=='managed-form' and entry.endswith('/Ext/Form.xml')
                declared(old,bind_native=layout and final_state is None);declared(target,bind_native=layout and final_state is None)
                if layout:
                    forms[oid]=(name,old,target)
                    common_names.update(common_form_attributes.candidate_names(old))
                    common_names.update(common_form_attributes.candidate_names(target))
                    parent=declarations[oid]['parent_id']
                    if declarations[oid]['kind']!='CommonForm':load(parent,required=False)
    # Find aliases by names in the authoritative coverage, then require the
    # exact GeneratedType declaration. No class-specific type-writing rules.
    by_name={};target_names={}
    for oid,row in data['objects'].items():
        definition=row['definition'] or native_home_forms.get(oid)
        if definition:
            by_name.setdefault(definition['name'],set()).add(oid)
            if oid in final_objects and oid not in final_records:target_names.setdefault(definition['name'],set()).add(oid)
    for oid,row in final_records.items():target_names.setdefault(row['name'],set()).add(oid)
    for cls,name in named:
        old={oid for oid in by_name.get(name,()) if native.val(objects[oid][0][2])==cls}
        new={oid for oid in target_names.get(name,()) if native.val(final_objects[oid][0][2])==cls}
        if not (old or new) or len(old)>1 or len(new)>1:raise ValueError('Missing or ambiguous partial design-time reference: '+name)
        for oid in old|new:load(oid)
    for name in common_names:
        for oid in by_name.get(name,set())|target_names.get(name,set()):
            if native.val((final_objects.get(oid) or objects[oid])[0][2])==common_form_attributes.CLASS:
                load(oid)
    native_group_root=None
    unresolved=set()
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
        candidates=set().union(*(by_name.get(part,set())|target_names.get(part,set()) for part in alias.partition(':')[2].split('.')[1:]))
        before=set();after=set()
        for oid in sorted(candidates):
            previous,current=type_candidates(oid)
            if previous is not None and alias in compiled_graph.generated_type_aliases(previous):before.add(oid)
            if current is not None and alias in compiled_graph.generated_type_aliases(current):after.add(oid)
        if not (before or after) and alias not in ordinary_aliases:
            unresolved.add(alias)
            continue
        if not (before or after) or len(before)>1 or len(after)>1:
            raise ValueError('Missing or ambiguous partial generated type declaration: '+alias)
        for oid in sorted(before|after):load(oid)
    all_streams={name for names in structured.values() for name in names}
    source_read=read_source or (lambda names:cf_records.read_records(source,names))
    target_read=read_target or (lambda names:cf_records.read_records(directory/'compiled.cf',names))
    left=source_read(set(changed)|all_streams)
    right=target_read(set(changed)|all_streams)
    form_options={};scoped_types={}
    if (forms or unresolved) and final_state is None:
        from crs_tools.changes.native_input_context import owner_verifier
        verify_input=owner_verifier(data,state,rows,objects,source_read,review['platform'],frozen=folder/'xml')
    for oid in changed:
        documents=[native.Parser(image[oid].decode('utf-8-sig')).documents() for image in (left,right)]
        if unresolved and oid not in forms:
            path=declarations[oid]['path']
            previous,current=texts[oid]
            old=verify_input(path,previous,left[oid])
            new=verify_input(path,current,right[oid])
            if old.types or new.types:
                used.update(old.owners|new.owners)
                scoped_types[oid]=old,new
        counts=[compiled_metadata.guid_counts(tree) for tree in documents]
        values={value for value in counts[0].keys()|counts[1].keys() if counts[0].get(value,0)!=counts[1].get(value,0)}
        kind=declarations[oid]['kind'];assets={**native_asset_owners.named_style_owners(data['objects'],state['root_id']),**native_asset_owners.asset_owners(declarations)}
        direct=set()
        if kind=='CommonAttribute':
            direct=set().union(*(common_attribute_references.roles(tree).keys() for tree in documents))
        unchanged=set()
        if structured[oid]:
            from crs_tools.changes import external_dependencies
            references=[external_dependencies.stream_references(kind,oid,image[oid],{name:image[name] for name in structured[oid]},assets) for image in (left,right)]
            values.update(references[0]^references[1]);unchanged=references[0]&references[1]
            if oid in forms and final_state is None:
                stream,previous,current=forms[oid]
                path=declarations[oid]['path'][:-4]+'/Ext/Form.xml'
                old_bindings=verify_input(path,previous,left[stream])
                new_bindings=verify_input(path,current,right[stream])
                if old_bindings.types or new_bindings.types or old_bindings.linked or new_bindings.linked:
                    used.update(old_bindings.owners|new_bindings.owners)
                    scoped_types[oid]=old_bindings,new_bindings
                prior=old_bindings.feature_owners
                final=new_bindings.feature_owners
                if prior or final:
                    used.update(prior.values());used.update(final.values())
                    form_options[oid]=dict(_source_native_feature_owners=prior,_compiled_native_feature_owners=final)
                    for key in prior.keys()|final.keys():
                        if counts[0].get(key,0)!=counts[1].get(key,0):continue
                        if (key in prior,key in final)==(key in references[0],key in references[1]):
                            values.discard(key)
        for value in values:
            owner=value if value in data['objects'] or value in final_records else features.get(value)
            if owner in direct and data['objects'][owner]['definition'] is None:
                if rows.get(owner)!=state['objects'].get(owner):
                    raise ValueError('Referenced common attribute target differs from partial source: '+owner)
                used.add(owner)
            elif owner is not None:load(owner)
        for value in unchanged:
            owner=value if value in data['objects'] or value in final_records else features.get(value)
            if owner is not None and rows.get(owner)==state['objects'].get(owner):load(owner,required=False)
    unresolved.difference_update(alias for pair in scoped_types.values() for binding in pair for alias in binding.types)
    if unresolved:raise ValueError('Missing or ambiguous partial generated type declaration: '+min(unresolved))
    attributes={oid for oid in changed if declarations[oid]['kind']=='CommonAttribute'}
    availability=common_form_attributes.changed_rules(left,right,attributes)
    watchers=common_form_attributes.retained_watchers(objects,availability,forms)
    used.update(verified_form_owners(watchers,rows,state))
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
    group={native_group_root} if native_group_root is not None else set()
    left.update(source_read((declarations.keys()|group)-left.keys()))
    right.update(target_read((targets.keys()|group)-right.keys()))
    if native_group_root is not None and left[native_group_root]!=right[native_group_root]:
        raise ValueError('Partial compiler changed the native type-group root')
    for oid in used:
        if rows[oid]!=state['objects'][oid]:raise ValueError('Referenced partial source changed: '+oid)
    target_context=dict(final_objects)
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
            for stream,_,_ in forms.values():
                resolver.bound_links(native_form_reader.bundle(image[stream]))

        discover(declarations,left,source_read,objects)
        right.update(target_read(targets.keys()-right.keys()))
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
            documents=[native.Parser(image[oid].decode('utf-8-sig')).documents() for image in (left,right)]
            counts=[dependencies.without_collections(compiled_metadata.guid_counts(body),index.facts(oid).children)
                    for body,index in zip(documents,(source_index,target_index))]
            dependencies.exclude_default_role_markers(source_index,target_index,documents,oid,counts)
            dependencies.validate_reference_changes(source_index,target_index,+counts[0],+counts[1],oid)
        old=native.metadata_relations(frames[oid].metadata[14]);xml=targets[oid]['xml']
        current_options={**options,**form_options.get(oid,{})}
        if oid in scoped_types:
            previous,current=scoped_types[oid]
            current_options.update(_source_types=previous.bind_index(source_index),
                                   _compiled_types=current.bind_index(target_index))
        if oid in verified_types:
            from crs_tools.changes import external_function_types
            external_function_types.verify_bindings(xml,oid,right[oid],verified_types[oid],target_index)
        if oid in forms:
            stream,source_index.inventory[oid]['xml'],xml=forms[oid]
            parent=targets[oid]['parent_id']
            if oid in opaque_forms:
                from crs_tools.changes.external_dependencies import stream_ids

                kind=targets[oid]['kind']
                old_ids=stream_ids(kind,left[oid],left[stream]);new_ids=stream_ids(kind,right[oid],right[stream])
                dependencies.validate_reference_changes(source_index,target_index,dict.fromkeys(old_ids,1),dict.fromkeys(new_ids,1),oid,
                    label='opaque form')
            kind='CommonForm' if targets[oid]['kind']=='CommonForm' else targets[oid]['kind'].removesuffix('Form')
            if kind in native_form_bindings.owners() and parent in targets:
                owner=native.Parser(right[parent].decode('utf-8-sig')).documents()[0]
                compiled_metadata.validate_form_paths(xml,owner,kind,index=current_options['_compiled_types'],parent=parent,
                                                       native_form=native_form_reader.interface(right[stream]))
        relation=dependencies.reconcile(current_options,dict(object_id=oid,object_xml=xml),right[oid],right,old,left[oid],left)
        if oid in opaque and old.keys()-native.metadata_relations(relation).keys():
            raise ValueError('Cannot remove partial dependencies while an opaque companion is unverified: '+oid)
        result[oid]=relation
    removed=set();deleted_types=set()
    for oid in feature_updates or {}:
        deleted=set(source_index.facts(oid).features)-set(target_index.facts(oid).features)
        removed.update(deleted)
        for feature,values in compiled_graph.generated_owners(declarations[oid]).items():
            if feature in deleted:deleted_types.update(values)
    if removed:
        check_inline_deletions(source,data,state,rows,objects,right,result,changed,removed|deleted_types,folder,
            read_source=read_source,ensure_declaration=ensure_declaration,target_owners=native_asset_owners.assets(target_index),
            deleted_types=deleted_types,iter_source_bodies=iter_source_bodies)
    return result,sorted(used-set(changed))


def check_inline_deletions(source,data,state,rows,objects,after,relations,changed,removed,folder,*,affected=None,
                           read_source=None,ensure_declaration=None,target_owners=None,verify_all_bodies=False,
                           final_streams=None,created=(),deleted_types=frozenset(),iter_source_bodies=None):
    """Check final bodies and structured streams against removed UUIDs."""
    from crs_tools.changes import external_dependencies
    created=set(created)
    affected=set(changed) if affected is None else set(affected);watchers=set(changed)|created;owners={}
    final_streams=final_streams or {}
    for oid,docs in objects.items():
        relation=native.metadata_relations(relations.get(oid,docs[0][14]))
        if removed & relation.keys():raise ValueError('Final partial graph references deleted metadata: '+oid)
        if external_dependencies.watched(docs[0]) or affected & relation.keys():watchers.add(oid)
    externals={}
    for oid in watchers:
        if oid in created:
            if oid in state['objects'] or oid not in objects or oid not in final_streams:
                raise ValueError('Missing final descriptor for new deletion consumer: '+oid)
            externals[oid]=final_streams[oid]
            if ({oid}|externals[oid])-after.keys():
                raise ValueError('Missing compiled record for new deletion consumer: '+oid)
            continue
        if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Retained deletion watcher changed; refresh partial basis: '+oid)
        externals[oid]=final_streams.get(oid,state['objects'][oid]['externals'])
        definition=data['objects'].get(oid,{}).get('definition')
        if definition is not None and ensure_declaration is not None and externals[oid]:ensure_declaration(oid)
        if definition is not None and definition['path'] in data['files']:
            name=definition['path'];node=metadata_xml(frozen_bytes(folder/'xml',name,data['files'][name]),oid)
            owners[oid]=dict(id=oid,kind=definition['kind'],name=definition['name'],path=name,node=node)
    assets=native_asset_owners.asset_owners(owners)
    assets.update((key,row) for key,row in (target_owners or {}).items() if row['object_id'] in final_streams)
    assets.update(native_asset_owners.style_reference_owners(native_asset_owners.named_style_owners(data['objects'],state['root_id']),target_owners or {},removed))
    root=state['root_id'];structured={};native_features={}
    kinds={oid:metadata_identifiers.class_labels()[native.val(objects[oid][0][2])] for oid in watchers}
    for oid in watchers:
        kind=kinds[oid]
        assets.setdefault(oid,dict(kind=kind,object_id=oid))
        if oid not in created and oid not in owners and kind!='Configuration':
            unbound={}
            for key in externals[oid]:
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

    with ExitStack() as opened:
        reader=None

        def read(names):
            nonlocal reader
            if not names:return {}
            if read_source is not None:return read_source(names)
            if reader is None:reader=opened.enter_context(cf_records.open_cf_records(source,file_backed=True))
            return {name:reader(name)[1] for name in sorted(names)}

        source_root={}
        if root in watchers and root not in owners and any(
                key.partition('.')[0]!=root for key in externals[root]):
            from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS,contained_objects
            source_root=read({root})
            documents=native.Parser(source_root[root].decode('utf-8-sig')).documents()
            common=contained_objects(documents,root,state['platform'])[ROOT_FEATURE_CLASS]
            if common not in native_streams.identities(objects[root][0]) or common in assets:
                raise ValueError('Retained configuration stream owner differs from native root')
            assets[common]=dict(kind='Configuration',object_id=root)
        for oid in watchers:
            roles=native_streams.roles(kinds[oid],oid,externals[oid],assets)
            structured[oid]={key for key,role in roles.items() if role in native_streams.STRUCTURED_ROLES}
        identity_checks=native_features.keys()|{oid for oid in watchers-created
            if oid not in owners and not state['objects'][oid]['externals'] and kinds[oid]!='Configuration'}
        ordered=sorted(watchers)

        def body_references(body):
            nodes=native.Parser(body.decode('utf-8-sig')).documents()
            found=native_identity.atoms(nodes)&removed
            if deleted_types:found.update(metadata_type_references.type_ids(nodes)&deleted_types)
            return found

        for start in range(0,len(ordered),32):
            group=ordered[start:start+32]
            wanted=set(group)
            for oid in group:
                keys=structured.get(oid,())
                wanted.update(keys)
                if oid in created:continue
                if any(key not in state['objects'][oid]['externals'] and key not in after for key in keys):
                    raise ValueError('Final deletion check needs the new native stream: '+oid)
            prior={**read(((wanted-after.keys())|(identity_checks&wanted))-source_root.keys()),**source_root}
            for oid in group:
                if oid in identity_checks:
                    docs=native.Parser(prior[oid].decode('utf-8-sig')).documents()
                    native_identity.common_identity(docs,oid,native.val(objects[oid][0][9]))
                    for feature in native_features.get(oid,()):native_identity.common_identity(docs,feature)
                body=after[oid] if oid in after else prior[oid]
                found=body_references(body)
                if structured.get(oid):
                    streams={key:after[key] if key in after else prior[key] for key in structured[oid]}
                    found.update(external_dependencies.stream_references(kinds[oid],oid,body,streams,assets)&removed)
                if found:raise ValueError('Final partial native content references deleted metadata: '+oid+'; '+','.join(sorted(found)))
        if not (verify_all_bodies or deleted_types):return

        retained=objects.keys()-watchers
        for oid in sorted(retained):
            if rows.get(oid)!=state['objects'].get(oid):
                raise ValueError('Retained deletion source changed; refresh partial basis: '+oid)
        missing=sorted(retained-after.keys())
        from_source=(iter_source_bodies(missing) if iter_source_bodies is not None
                     else ((oid,read({oid})[oid]) for oid in missing))

        def effective_bodies():
            for oid in sorted(retained&after.keys()):yield oid,after[oid]
            yield from from_source

        if verify_all_bodies:
            for oid,body in effective_bodies():
                found=body_references(body)
                if found:raise ValueError('Final partial native content references deleted metadata: '+oid+'; '+','.join(sorted(found)))
        else:
            metadata_type_references.validate_final_types(effective_bodies(),deleted_types)
