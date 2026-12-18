"""Validate incoming structural exports against the confirmed native cache.

The submitted objects remain immutable. Other objects may be added, removed or
renamed; retained UUIDs cannot change class or parent. No metadata is synthesized.
"""
from crs_tools.formats.native_metadata import splice
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file
from pathlib import PurePosixPath

from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.exports import configuration_export as export
from crs_tools.formats import cf_records
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_collections
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_picture
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import compiled_metadata
from crs_tools.changes.native_owner_paths import child_paths, root_resource_routes, stored_path
from crs_tools.metadata import metadata_structure
from crs_tools.repository.cf_versions import digest


BUNDLE_CODECS={'Picture','Help'}
BOOTSTRAP_CODECS={'HomePageWorkArea':'home page','CommandInterface':'command interface',
                  'ClientApplicationInterface':'client application interface','StandaloneContent':'standalone content'}
ROOT_STREAM_CODECS={'Module'}|BOOTSTRAP_CODECS.keys()|BUNDLE_CODECS


def root_stream_scope(previous,updated,expected,current,*,codecs=ROOT_STREAM_CODECS):
    """Find resources that need proof even when the root body is unchanged."""
    routes=native_streams.routes('Configuration')
    def codec(key):return routes.get('.'+key.partition('.')[2],{}).get('codec')
    added_or_removed={key for key in previous.keys()^updated.keys() if codec(key) in codecs}
    changed_content={key for key in previous.keys()&updated.keys()
                     if codec(key) in codecs and expected.get(key)!=current.get(key)}
    return added_or_removed|changed_content


def verify_root_body(reference,state,source,received):
    """Account for every changed byte of a verified incoming opaque root."""
    root=state['root_id']
    before={oid:row['class_id'] for oid,row in reference['objects'].items() if row['parent_id']==root}
    after={oid:row['class_id'] for oid,row in state['objects'].items() if row['parent_id']==root}
    platform=state['platform'];classes=set(before.values())|set(after.values())
    _,left,_=native_collections.groups(source,root,'Configuration',platform,classes)
    _,right,_=native_collections.groups(received,root,'Configuration',platform,classes)
    if {oid:cls for cls,ids in right.items() for oid in ids}!=after:
        raise ValueError('Incoming native root registrations differ from repository state')
    changes={cls:ids for cls,ids in right.items() if ids!=left.get(cls)}
    reconstructed, groups = native_collections.edit_collections(
        source, received, root, 'Configuration', platform, before, changes, {},
        keep_source_body=True, reviewing=True)
    proof={'native_root_collections':groups} if groups else {}
    changed_fields=reconstructed!=received
    role_class=metadata_identifiers.class_id('Role')
    language_class=metadata_identifiers.class_id('Language')
    removed_roles=set(left.get(role_class,()))-set(right.get(role_class,()))
    removed_languages=set(left.get(language_class,()))-set(right.get(language_class,()))
    if not (changed_fields or removed_roles or removed_languages):
        return proof

    original=reconstructed.decode('utf-8-sig')
    target=received.decode('utf-8-sig')
    source_docs=native.Parser(original).documents()
    target_docs=native.Parser(target).documents()
    edits=[]
    if changed_fields or removed_roles:
        fields=native_configuration_reader.default_role_fields
        prior_roles,prior_scalar,prior_group=fields(source_docs,root,platform)
        next_roles,next_scalar,next_group=fields(target_docs,root,platform)
        if (any(before.get(oid)!=role_class for oid in prior_roles)
                or any(after.get(oid)!=role_class for oid in next_roles)):
            raise ValueError('Incoming Configuration DefaultRoles includes an unregistered role')
        if prior_roles!=next_roles:
            edits.append((prior_group.start,prior_group.end,target[next_group.start:next_group.end]))
            if prior_roles[:1]!=next_roles[:1]:
                edits.append(native_collections.scalar_edit(prior_scalar,next_scalar,target))
            proof['native_root_default_roles']=dict(before=list(prior_roles),after=list(next_roles))
    if changed_fields or removed_languages:
        field=native_configuration_reader.default_language_field
        prior_language,prior_node=field(source_docs,root,platform)
        next_language,next_node=field(target_docs,root,platform)
        if (prior_language is not None and before.get(prior_language)!=language_class
                or next_language is not None and after.get(next_language)!=language_class):
            raise ValueError('Incoming Configuration DefaultLanguage is not a registered language')
        if prior_language!=next_language:
            edits.append(native_collections.scalar_edit(prior_node,next_node,target))
            proof['native_root_default_language']=dict(before=prior_language,after=next_language)
    if changed_fields:
        fields=native_configuration_reader.text_property_fields
        prior_text=fields(source_docs,root,platform)
        next_text=fields(target_docs,root,platform)
        changes_text={}
        normalize=native_configuration_reader.normalize_text_property
        for name,left in prior_text.items():
            right=next_text.get(name)
            if right is None:continue
            before_value=normalize(native.val(left))
            after_value=normalize(native.val(right))
            if before_value!=after_value:
                edits.append(native_collections.scalar_edit(left,right,target))
                changes_text[name]=dict(before=before_value,after=after_value)
        if changes_text:
            proof['native_root_properties']=changes_text
    if changed_fields and not edits:
        if changes:
            raise ValueError('Incoming root bytes differ outside changed stored collections')
        raise ValueError('Opaque root properties changed without a proven collection or property change')
    if edits and splice(reconstructed,original,edits)!=received:
        raise ValueError('Incoming root bytes differ outside verified registrations and root properties')
    return proof


def homepage_names(state,cf,identities):
    """Resolve each native form/role link by reading only its ownership chain."""
    if not identities:return []
    root=state['root_id'];objects=state['objects'];labels=metadata_identifiers.class_labels()
    needed=set();pending=list(identities)
    while pending:
        oid=pending.pop()
        if oid==root or oid in needed:continue
        if oid not in objects:raise ValueError('Incoming home page references an unknown object: '+oid)
        needed.add(oid);pending.append(objects[oid]['parent_id'])
    records=cf_records.read_records(cf,needed)
    names={root:''}
    def name(oid,seen=()):
        if oid not in names:
            if oid in seen:raise ValueError('Cyclic native home page reference owner')
            row=objects[oid];kind=labels.get(row['class_id'])
            if kind is None:raise ValueError('Unknown home page reference class: '+oid)
            identity=native_identity.common_identity(native.Parser(records[oid].decode('utf-8-sig')).documents(),oid)
            leaf=native.val(identity[2])
            if not leaf or any(c in leaf for c in '/\\:.'):raise ValueError('Invalid native home page link name: '+oid)
            parent=name(row['parent_id'],seen+(oid,))
            names[oid]=(parent+'.' if parent else '')+native_streams.family(kind)+'.'+leaf
        return names[oid]
    for oid in identities:
        kind=labels.get(objects[oid]['class_id'],'')
        if kind!='Role' and not kind.endswith('Form'):
            raise ValueError('Incoming home page link is not a form or role: '+oid)
    result={name(oid) for oid in identities}
    if len(result)!=len(identities):raise ValueError('Ambiguous native home page link names')
    return sorted(result)


def verify_root_changes(reference,receipt,state,source_cf,received_cf,*,stream_scope=None):
    """Check selected streams and the restricted body changes of an opaque root."""
    from crs_tools.exports import export_coverage
    from crs_tools.formats import module_stream
    from crs_tools.metadata import native_resource_references

    root=state['root_id'];previous=receipt['source_objects'][root]['externals']
    opaque_root=reference['objects'][root]['definition'] is None
    updated=state['objects'][root]['externals'];expected=receipt['expected_entries'];current=state['entries']
    if root in receipt['expected_objects']:raise ValueError('Root submission changed')
    added=updated.keys()-previous.keys();removed=previous.keys()-updated.keys()
    modified={key for key in previous.keys()&updated.keys() if previous[key]!=updated[key] or expected[key]!=current.get(key)}
    changed=added|removed|modified
    if stream_scope is not None:
        if not stream_scope<=changed:raise ValueError('Invalid root stream change scope')
        changed=stream_scope
    added&=changed;removed&=changed
    if added&expected.keys() or removed&current.keys():raise ValueError('Root stream changed ownership')
    routes=root_resource_routes(reference) if changed else {}
    canonical=native_streams.routes('Configuration')
    unbound={}
    for key in changed-routes.keys():
        route=canonical.get('.'+key.partition('.')[2])
        if route is not None and route['codec'] in ROOT_STREAM_CODECS:unbound[key]=route
    if unbound:
        existing_paths={name.casefold() for name in reference['files']}
        routes.update({key:route for key,route in unbound.items() if route['path'].casefold() not in existing_paths})
    if any(key not in routes or routes[key]['codec'] not in ROOT_STREAM_CODECS for key in changed):
        raise ValueError('Unsupported opaque stream changed' if opaque_root else 'Unsupported root stream changed')
    if len({routes[key]['path'] for key in changed})!=len(changed):raise ValueError('Ambiguous incoming root resource path')
    before=cf_records.read_records(source_cf,(changed-added)|{root})
    after=cf_records.read_records(received_cf,(changed-removed)|{root})
    if any(digest(raw)!=expected[key] for key,raw in before.items()) or any(
            digest(raw)!=current[key] for key,raw in after.items()):
        raise ValueError('Root body or stream differs from its verified generation')
    proof={}
    if opaque_root and before[root]!=after[root]:
        proof.update(verify_root_body(reference,state,before[root],after[root]))
    if not proof and not (added or removed) and all(before[key]==after[key] for key in changed):
        raise ValueError('Opaque root version or properties changed without a proven collection change or resource edit')
    if not changed:return proof
    platform=state['platform'];assets={}
    for image in (before,after):
        docs=native.Parser(image[root].decode('utf-8-sig')).documents()
        common=native_configuration_reader.contained_objects(docs,root,platform)[native_configuration_reader.ROOT_FEATURE_CLASS]
        if assets and common not in assets:raise ValueError('Root stream feature identity changed')
        assets={oid:dict(kind='Configuration',object_id=root) for oid in (root,common)}
    removed_objects=receipt['source_objects'].keys()-state['objects'].keys()
    streams={}
    for key,role in native_streams.roles('Configuration',root,changed,assets).items():
        action='create' if key in added else 'delete' if key in removed else 'modify'
        row=dict(path=routes[key]['path'],codec=routes[key]['codec'],sha256=current.get(key),action=action)
        if role=='module':
            raw=after[key] if key in after else before[key]
            text=export_coverage._module(raw)
            old_companions=module_stream.module_companions(before[key]) if key in before else {}
            new_companions=module_stream.module_companions(after[key]) if key in after else {}
            valid=(old_companions==new_companions if action=='modify' else
                   module_stream.default_module_companions(old_companions or new_companions))
            if text is None or not valid:
                raise ValueError('Incoming opaque root module is not a verified text edit: '+key)
            if action!='delete':row['text_sha256']=digest(text.encode('utf-8'))
        elif role in ('command-interface','home-page','standalone-content'):
            old=native_resource_references.references(role,before[key]) if key in before else set()
            new=native_resource_references.references(role,after[key]) if key in after else set()
            if new&removed_objects:raise ValueError('Incoming root resource references a removed object: '+key)
            row['references']=dict(added=sorted(new-old),removed=sorted(old-new))
            if role=='home-page' and action!='delete':row['names']=homepage_names(state,received_cf,new)
        elif role=='client-application-interface':
            if action!='delete':native_resource_references.validate_client_application_interface(after[key])
        elif row['codec']=='Picture':
            if action!='delete':
                binary,transparent,point=native_picture.payload(after[key])
                row['picture']=dict(sha256=digest(binary),transparent=transparent,pixel=point)
        elif role!='help':raise ValueError('Incoming root stream has an invalid codec: '+key)
        streams[key]=row
    proof['native_root_streams']=streams
    return proof


def verify_help_export(current,received,cf,key,proof,folder):
    """Check the entire represented bundle, including empty native Help."""
    from xml.etree import ElementTree as ET
    from crs_tools.exports import export_coverage
    from crs_tools.changes import xml_compare
    from crs_tools.changes.xml_metadata_references import EXTERNAL

    root=current['root_id'];name=proof['path'];entry=current['entries'].get(key,{})
    if entry.get('owner_id')!=root or entry['outputs'] and entry['status']!='supported':
        raise ValueError('Incoming root help has an invalid native owner or export: '+name)
    prefix=folder.casefold()+'/'
    names={path for path in current['files'] if path.casefold()==name.casefold() or path.casefold().startswith(prefix)}
    if names!=set(entry['outputs']) or len(entry['outputs'])!=len(names):
        raise ValueError('Incoming root help lacks its complete owned bundle: '+name)
    for other,row in current['entries'].items():
        if other!=key and names.intersection(row['outputs']):raise ValueError('Incoming root help has a competing file owner: '+name)
    files={}
    for path in names:
        row=current['files'][path]
        if row['owner_ids']!=[root]:raise ValueError('Incoming root help file owner changed: '+path)
        files[path]=frozen_bytes(received,path,row)
    tag='{'+EXTERNAL+'}'
    pages=[]
    if name in files:
        text=files[name].decode('utf-8-sig');xml_compare.document(text);index=ET.fromstring(text)
        if (index.tag!=tag+'Help' or index.attrib.keys()-{'version'} or (index.text or '').strip()
                or any(node.tag!=tag+'Page' or node.attrib or len(node) or (node.tail or '').strip() for node in index)):
            raise ValueError('Incoming root help has an invalid index: '+name)
        pages=[native_asset_owners.asset_component(node.text) for node in index]
        if len(pages)!=len(set(pages)):raise ValueError('Incoming root help has duplicate pages: '+name)
    if cf is None:raise ValueError('Incoming root help requires its confirmed native stream')
    raw=cf_records.read_records(cf,{key})[key]
    if digest(raw)!=proof['sha256']:raise ValueError('Incoming root help native stream changed: '+key)
    matched=set()
    def require(path):
        if path not in files:raise ValueError('Incoming root help is missing an expected file: '+path)
        matched.add(path)
    export_coverage._help(raw,name,files,require,exact=True)
    if matched!=names or pages and matched=={name}:
        raise ValueError('Incoming root help differs from its native bundle: '+name)
    return not files


def verify_compiled_root_exports(current,received,cf,streams,compiler,platform):
    """Recompile whole root XML resources and compare every native value."""
    from crs_tools.changes import bootstrap_context
    from crs_tools.exports import export_coverage
    from crs_tools.changes import object_resources
    from crs_tools.runtime import resource_limits as limits
    from crs_tools.changes import standalone_exchange
    import tempfile
    from pathlib import Path
    from crs_tools.changes.xml_compare import file_document
    from crs_tools.changes.xml_metadata_references import EXTERNAL,read

    root=current['root_id'];files={};rebuild={};empty=set();standalone={}
    native_rows=cf_records.read_records(cf,set(streams)|{root})
    for key,proof in streams.items():
        codec=proof['codec'];name=proof['path'];entry=current['entries'].get(key,{})
        label=BOOTSTRAP_CODECS[codec]
        if digest(native_rows[key])!=proof['sha256']:
            raise ValueError(f'Incoming root {label} native stream changed: {key}')
        if entry.get('owner_id')!=root:
            raise ValueError(f'Incoming root {label} owner changed: {name}')
        is_empty=codec=='CommandInterface' and export_coverage.empty_command_interface(native_rows[key])
        row=current['files'].get(name)
        if row is None and is_empty and not entry['outputs']:
            empty.add(key);continue
        producers={other for other,record in current['entries'].items() if name in record['outputs']}
        if (row is None or row['owner_ids']!=[root] or entry['status']!='supported'
                or entry['outputs']!=[name] or producers!={key}):
            raise ValueError(f'Incoming root {label} lacks its canonical export: {name}')
        raw=frozen_bytes(received,name,row)
        namespace='http://v8.1c.ru/8.2/managed-application/core' if codec=='ClientApplicationInterface' else EXTERNAL
        if file_document(name,raw)[0]!='{'+namespace+'}'+codec:
            raise ValueError(f'Incoming root {label} has an invalid XML type: {name}')
        if codec=='HomePageWorkArea':
            refs,_=read(raw.decode('utf-8-sig'))
            if {value for value,_ in refs}!=set(proof['names']):
                raise ValueError('Incoming home page export differs from native links: '+name)
        if is_empty:
            if not object_resources.empty_file(proof,raw):
                raise ValueError('Incoming XML differs from native command interface: '+name)
        else:
            if codec=='StandaloneContent':
                canonical,raw,settings=standalone_exchange.incoming_file(current,key,raw,native_rows[key],native_rows[root],platform)
                standalone[key]=(canonical,settings)
            rebuild[key]=(proof,label);files[name]=raw
    if not rebuild:return empty
    codecs={proof['codec'] for proof,_ in rebuild.values()}
    with tempfile.TemporaryDirectory(prefix='incoming-root-resources-',dir=compiler.work) as directory:
        work=Path(directory);inputs=work/'xml';candidate=work/'resources.cf'
        bootstrap_context.write_root_resource_context(inputs,current,received,native_rows[root],platform,files,
            with_dependencies=bool(codecs-{'ClientApplicationInterface'}),
            project_subsystems=bool(codecs&{'CommandInterface','StandaloneContent'}),source=cf)
        compiler.execute('cf','bootstrap',inputs,candidate,'--platform',platform,'--base-free')
        compiled=cf_records.read_records(candidate,rebuild)
        for key,(proof,label) in rebuild.items():
            if key in standalone:
                _,settings=standalone[key];restored=standalone_exchange.install(compiled[key],settings)
                equal=standalone_exchange.contents(native_rows[key])==standalone_exchange.contents(restored)
            else:equal=object_resources.source_values_equal(proof,native_rows[key],compiled[key])
            if not equal:
                raise ValueError(f'Incoming XML differs from native {label}: {proof["path"]}')
    for key,(canonical,_) in standalone.items():
        name=streams[key]['path'];row=current['files'][name];sha=digest(canonical)
        if sha==row['sha256']:continue
        size=len(canonical);total=sum(item['bytes'] for item in current['files'].values())
        if size>limits.get('export_file_bytes') or total-row['bytes']+size>limits.get('export_total_bytes'):
            raise ValueError('Restored standalone export exceeds XML limits')
        frozen_file(received,name,row).write_bytes(canonical)
        row.update(bytes=size,sha256=sha)
    return empty


def restore_standalone_baseline(current,directory,cf,compiler,platform,key,checksum):
    """Use the same inverse proof for baseline initialization and incoming changes."""
    from crs_tools.changes.standalone_exchange import PATH

    proof={key:dict(codec='StandaloneContent',path=PATH,sha256=checksum)}
    verify_compiled_root_exports(current,directory,cf,proof,compiler,platform)


def verify_root_exports(current,received,streams,*,cf=None,compiler=None,platform=None):
    """Require complete owned outputs and match their independently read native values."""
    verified_empty=set();compiled_resources={}
    if not streams:return verified_empty
    routes=root_resource_routes(current);root=current['root_id']
    has_deletions=any(row['action']=='delete' for row in streams.values())
    paths={name.casefold() for name in current['files']} if has_deletions else set()
    for key,proof in streams.items():
        route=routes.get(key);name=proof['path']
        folder=PurePosixPath(name).with_suffix('') if proof['codec'] in BUNDLE_CODECS else None
        if proof['action']=='delete':
            if (key in current['entries'] or name.casefold() in paths
                    or folder is not None and any(path.startswith(folder.as_posix().casefold()+'/') for path in paths)):
                raise ValueError('Incoming deleted root resource still has an export: '+name)
            continue
        if proof['codec']=='Help':
            if verify_help_export(current,received,cf,key,proof,folder.as_posix()):verified_empty.add(key)
            continue
        if proof['codec'] in BOOTSTRAP_CODECS:
            compiled_resources[key]=proof;continue
        if proof['codec']=='Module' and name not in current['files']:
            entry=current['entries'].get(key,{})
            if (proof['text_sha256']==digest(b'') and entry.get('owner_id')==root
                    and not entry['outputs'] and not any(path.casefold()==name.casefold() for path in current['files'])):
                verified_empty.add(key);continue
        producers={oid for oid,row in current['entries'].items() if name in row['outputs']}
        if route is None or (route['path'],route['codec'])!=(name,proof['codec']) or producers!={key}:
            raise ValueError('Incoming root resource lacks its complete canonical export: '+key)
        raw=frozen_bytes(received,name,current['files'][name])
        if current['files'][name]['owner_ids']!=[root]:raise ValueError('Incoming root resource owner changed: '+name)
        if proof['codec']=='Module':
            text=raw.decode('utf-8-sig')
            if digest(text.encode('utf-8'))!=proof['text_sha256']:
                raise ValueError('Incoming root module export differs from native text: '+name)
        elif proof['codec']=='Picture':
            filename,transparent,point=native_picture.declaration(raw);binary=(folder/filename).as_posix()
            owners={other for other,row in current['entries'].items() if binary in row['outputs']}
            row=current['files'].get(binary)
            if (owners!={key} or set(current['entries'][key]['outputs'])!={name,binary}
                    or row is None or row['owner_ids']!=[root]):
                raise ValueError('Incoming root picture lacks its complete owned binary file: '+name)
            frozen_file(received,binary,row)
            expected=proof['picture']
            if dict(sha256=row['sha256'],transparent=transparent,pixel=point)!=expected:
                raise ValueError('Incoming root picture export differs from native payload or transparency: '+name)
        else:raise ValueError('Unsupported incoming root resource: '+name)
    if compiled_resources:
        verified_empty.update(verify_compiled_root_exports(current,received,cf,compiled_resources,compiler,platform))
    return verified_empty


def inspect(reference,current,state,receipt,cf,received,source,source_folder,*,verified_empty=()):
    old=reference['objects'];new=current['objects'];shared=old.keys() & new.keys()
    altered=set();definitions={};registrations={}
    root=state['root_id'];classes=metadata_identifiers.class_labels();native_children={};native_paths={};image={}
    children_by_parent={}
    for oid,row in new.items():children_by_parent.setdefault(row['parent_id'],{})[oid]=row['class_id']
    for oid in shared:
        if any(old[oid][key]!=new[oid][key] for key in ('class_id','parent_id')):
            raise ValueError('Incoming partial UUID changed class or parent: '+oid)
        before=old[oid]['definition'];after=new[oid]['definition']
        if before is not None and after is None:
            raise ValueError('Incoming exporter lost a represented metadata declaration: '+oid)
        if before and after and before['kind']!=after['kind']:
            raise ValueError('Incoming partial definition changed class: '+oid)
        if before!=after or set(old[oid]['entries'])!=set(new[oid]['entries']):altered.add(oid)
    for key in reference['entries'].keys() & current['entries'].keys():
        before=reference['entries'][key];after=current['entries'][key]
        if before['owner_id']!=after['owner_id']:
            raise ValueError('Incoming native entry changed owner: '+key)
        if before['outputs'] and before['status']=='supported' and after['status']!='supported' and key not in verified_empty:
            raise ValueError('Incoming exporter lost supported native output coverage: '+key)
        owner=after['owner_id']
        relocated=(owner in shared and old[owner]['definition']!=new[owner]['definition'])
        discovered=not before['outputs'] and before['status']!='supported' and after['status']=='supported'
        if (set(before['outputs'])!=set(after['outputs']) and not relocated and not discovered
                and state['entries'][key]==receipt['expected_entries'].get(key)):
            raise ValueError('Incoming exporter changed unchanged native output coverage: '+key)
    structural=bool(altered or old.keys()!=new.keys() or reference['files'].keys()!=current['files'].keys()
                    or reference['entries'].keys()!=current['entries'].keys())
    # Whole XML paths can change through a renamed ancestor. Verify their
    # schema-derived registration, not a guessed directory substitution.
    def declaration(oid):
        if oid not in definitions:
            row=new[oid]['definition']
            if row is None:raise ValueError('Incoming structural declaration is unavailable: '+oid)
            raw=frozen_bytes(received,row['path'],current['files'][row['path']])
            definitions[oid]=partial.metadata_xml(raw,oid)
        return definitions[oid]
    def registered_child_paths(oid):
        if oid not in registrations:
            registrations[oid]=child_paths(declaration(oid),new[oid]['definition']['path'])
        return registrations[oid]
    def native_body(oid):
        if oid not in image:image.update(cf_records.read_records(cf,{oid}))
        return native.Parser(image[oid].decode('utf-8-sig')).documents()
    def kind_of(oid):
        row=new[oid]
        if row['definition'] is not None:return row['definition']['kind']
        kind=classes.get(row['class_id'])
        if kind is None:raise ValueError('Incoming native owner has an unknown class: '+oid)
        return native_streams.family(kind)
    def owner_groups(oid,kind,body=None):
        if oid not in native_children:
            if body is None:body=native_body(oid)
            if kind=='Configuration':
                native_configuration_reader.common_properties(body,oid,state['platform'])
            elif new[oid]['definition'] is None:
                native_identity.common_identity(body,oid)
            children=children_by_parent.get(oid,{})
            groups=native_object_reader.stored_collections(body,kind,children.values())
            if {key:cls for cls,values in groups.items() for key in values}!=children:
                raise ValueError('Incoming native child map differs from repository state: '+oid)
            native_children[oid]=groups
        return native_children[oid]
    def native_path(oid,seen=()):
        if oid in native_paths:return native_paths[oid]
        if oid in seen:raise ValueError('Incoming native registration contains a cyclic owner: '+oid)
        kind=kind_of(oid)
        if oid==root:
            if kind!='Configuration' or new[oid]['parent_id']!=native.ZERO:
                raise ValueError('Incoming configuration root changed identity')
            return 'Configuration.xml'
        parent=new[oid]['parent_id'];owner_kind=kind_of(parent)
        body=native_body(oid);identity=native_identity.common_identity(body,oid)
        name=native.val(identity[2]);cls=new[oid]['class_id']
        rules=metadata_structure.profile(owner_kind)['collections']
        matches=[row for row in rules if row['storage']=='stored_name' and row['item_type']==kind and row['item_class_id']==cls]
        groups=owner_groups(parent,owner_kind)
        if len(matches)!=1 or oid not in groups.get(cls,()):
            raise ValueError('Incoming native parent registration differs from the reported class or owner: '+oid)
        owner_path=native_path(parent,seen+(oid,))
        path=stored_path(owner_kind,owner_path,matches[0]['xml_name'],name)
        definition=new[oid]['definition']
        if definition is not None and (definition['path'],definition['name'])!=(path,name):
            raise ValueError('Incoming partial declaration differs from native parent registration: '+oid)
        native_paths[oid]=path
        return path
    for oid in shared-receipt['expected_objects'].keys():
        before=source['objects'].get(oid,{}).get('definition')
        if before and new[oid]['definition'] and state['entries'][oid]!=receipt['expected_entries'].get(oid):
            raw=frozen_bytes(source_folder/'xml',before['path'],source['files'][before['path']])
            if compiled_metadata.topology(partial.metadata_xml(raw,oid))!=compiled_metadata.topology(declaration(oid)):
                structural=True;altered.add(oid)
    for oid in altered | (new.keys()-old.keys()):
        row=new[oid];definition=row['definition']
        parent=row['parent_id']
        if parent in new and new[parent]['definition'] is None:native_path(oid)
        if definition is None:continue
        node=declaration(oid)
        if oid==state['root_id']:
            if definition['path']!='Configuration.xml' or definition['kind']!='Configuration':
                raise ValueError('Incoming configuration root changed identity')
        elif new[parent]['definition'] is not None:
            paths=registered_child_paths(parent)
            match=paths.get((definition['kind'],definition['name']))
            if (match is None or match[0]!=definition['path']
                    or match[1].get('item_class_id') not in (None,row['class_id'])):
                raise ValueError('Incoming partial declaration differs from parent registration: '+oid)
    for parent in {old[oid]['parent_id'] for oid in old.keys()-new.keys()}&new.keys():
        if new[parent]['definition'] is None:owner_groups(parent,kind_of(parent))
    # Bind changed/new declarations to native contents in addition to the
    # previously verified owners whose declarations were unavailable.
    checked={oid for oid,row in new.items() if structural and row['definition'] and
             (oid not in old or state['entries'][oid]!=receipt['expected_entries'].get(oid)
              or oid in altered)}
    if checked-image.keys():image.update(cf_records.read_records(cf,checked-image.keys()))
    for oid in checked:
        node=declaration(oid);definition=new[oid]['definition']
        body=native_body(oid);common=oid
        if definition['kind']=='Configuration':
            xr=compiled_graph.XR
            ids=[item.findtext(xr+'ObjectId') for item in node.iter(xr+'ContainedObject')
                 if item.findtext(xr+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS]
            if len(ids)!=1:raise ValueError('Incoming configuration lacks a common identity')
            common=ids[0]
        native_identity.common_identity(body,common,definition['name'])
        for feature in node.iter():
            if feature is not node and feature.get('uuid'):
                native_identity.common_identity(body,native_identity.identifier(feature.get('uuid')),
                    feature.findtext(export.Q+'Properties/'+export.Q+'Name'))
        children=children_by_parent.get(oid,{})
        groups=owner_groups(oid,definition['kind'],body)
        paths=registered_child_paths(oid)
        for child in children:
            declared=new[child]['definition']
            if declared is None:continue
            match=paths.get((declared['kind'],declared['name']))
            if match is None or match[0]!=declared['path']:
                raise ValueError('Incoming XML child map differs from repository state: '+oid)
        for rule in metadata_structure.profile(definition['kind'])['collections']:
            cls=rule.get('item_class_id')
            if rule['storage']=='stored_name' and cls is not None:
                if sum(tag==rule['xml_name'] for tag,_ in paths)!=len(groups.get(cls,[])):
                    raise ValueError('Incoming XML child collection count differs from native body: '+oid)
    return dict(structural=structural,added_ids=sorted(new.keys()-old.keys()),
                removed_ids=sorted(old.keys()-new.keys()),altered_ids=sorted(altered))


def restore_complete_source(compiler_request,cf,directory,state,files,records,key):
    """Restore a complete source export whose native settings were not rendered."""
    from crs_tools.ibcmd import Driver
    from crs_tools.changes import standalone_exchange

    root=state['root_id'];scope=standalone_exchange.configuration_scope(records,files,root,include_context=True)
    scope['files'][standalone_exchange.PATH]['owner_ids']=[root]
    scope['entries'][key].update(owner_id=root,status='supported')
    with Driver(compiler_request) as compiler:
        restore_standalone_baseline(scope,directory,cf,compiler,state['platform'],key,state['entries'][key])
    files[standalone_exchange.PATH]=(directory/standalone_exchange.PATH).read_bytes()
