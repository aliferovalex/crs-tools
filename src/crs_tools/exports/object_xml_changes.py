"""Selected-object XML export through ibcmd-rs; no native property decoder."""
import base64
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from xml.etree import ElementTree as E

from crs_tools.formats import xml_namespaces
from crs_tools.repository import external_data
from crs_tools.changes import external_dependencies
from crs_tools.exports.export_coverage import OmittedPredefinedExport, declaration_node
from crs_tools.storage import history_xml_cache
from crs_tools.compiler import ibcmd_runtime
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata.forms import native_form_roles
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import object_changes
from crs_tools.compiler.compiler_report import ExportUnavailable
from crs_tools.repository import cf_versions
from crs_tools.exports import object_view_context
from crs_tools.runtime import platform_profiles
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.repository import repository_metadata
from crs_tools.changes import serialization_context
from crs_tools.changes import standalone_exchange
from crs_tools.changes import xml_compare


class UnexportableAssets(ExportUnavailable):
    def __init__(self, names):
        super().__init__('Compiler reports unsupported properties in requested native assets')
        self.names = frozenset(names)


def compiler_record_versions(metadata):
    """Provide UUIDs for the temporary CF service table, never for a repository request."""
    if repository_metadata.revision(metadata) == '5':
        return dict(local=s.val(metadata[8]), externals=serialization_context.external_versions(metadata[11]))

    return dict(local=repository_metadata.compiler_uuid(repository_metadata.version_bytes(metadata, 8).hex()),
                externals={name:repository_metadata.compiler_uuid(value)
                           for name, value in repository_metadata.stream_versions(metadata).items()})


def snapshot_rows(encoded_snapshots, oid, *, declaration_only=False):
    image, records, objects = {}, {}, {}
    for encoded in encoded_snapshots:
        packed = s.decode_storage(encoded)
        raw, _ = s.read_record(packed, 12)
        docs = s.Parser(raw.decode('utf-8-sig')).documents()
        m = docs[0]
        key = str(uuid.UUID(s.val(m[1])))
        row = external_data.extract_many(packed, {key}, partial_externals=declaration_only or key!=oid)[key]
        if key in objects:
            raise ValueError('Duplicate context object')
        objects[key] = docs
        image[key] = s.inflate(base64.b64decode(row['data'], validate=True))
        records[key] = compiler_record_versions(m)
        for stream in row['externals']:
            if stream['name'] in image:
                raise ValueError('Duplicate context stream')
            image[stream['name']] = s.inflate(base64.b64decode(stream['data'], validate=True))
    return dict(image=image, objects=objects, versions=records)


def rows(encoded_snapshots, oid, *, declaration_only=False):
    data = snapshot_rows(encoded_snapshots, oid, declaration_only=declaration_only)
    frames = {key: docs[0] for key, docs in data['objects'].items()}
    return native_rows(data['image'], frames, data['versions'], oid)


def metadata_name(metadata,oid):
    """Canonical compiler selector from coherent ownership descriptors."""
    labels = metadata_identifiers.class_labels()
    visited = set()
    def full_name(key):
        if key in visited:
            raise ValueError('Cyclic snapshot ownership')
        visited.add(key)
        if key not in metadata:
            raise ExportUnavailable('Missing ancestor snapshot: '+key)
        m = metadata[key]; kind = labels.get(s.val(m[2])); name = s.val(m[9]); parent = s.val(m[3])
        if kind is None:
            raise ExportUnavailable('Unknown metadata class: '+s.val(m[2]))
        kind = metadata_structure.xml_name(kind)
        if parent == s.ZERO:
            if kind != 'Configuration': raise ValueError('Root snapshot is not Configuration')
            return 'Configuration'
        if not re.fullmatch(r'[^\W\d]\w{0,79}', name, re.UNICODE):
            raise ValueError('Invalid object name in snapshot')
        owner = full_name(parent)
        if owner == 'Configuration': return kind+'.'+name
        if kind.endswith('Form'): kind = 'Form'
        elif kind.endswith('Template'): kind = 'Template'
        return owner+'.'+kind+'.'+name
    return full_name(oid)


def owned_template_parent(image,frames,oid,platform):
    """Prove a real schema-declared Template child before selecting its parent."""
    m=frames[oid];labels=metadata_identifiers.class_labels();kind=labels.get(s.val(m[2]),'')
    if kind=='CommonTemplate' or not kind.endswith('Template'):return None
    return stored_parent(image,frames,oid,platform)


def stored_parent(image,frames,oid,platform):
    """Prove a stored edge and common identity independently of compiler labels."""
    from crs_tools.metadata import native_identity
    m=frames[oid];labels=metadata_identifiers.class_labels()
    parent=s.val(m[3])
    if parent not in frames or parent not in image or oid not in image:raise ExportUnavailable('Stored object or parent body is missing')
    parent_kind=labels.get(s.val(frames[parent][2]),'')
    rules=[row for row in metadata_structure.profile(parent_kind)['collections']
        if row['storage']=='stored_name' and row.get('item_class_id')==s.val(m[2])]
    plan=object_view_context.plan(image[parent],parent,parent_kind,platform,include_extension=True)
    if len(rules)!=1 or not any(row['class_id']==s.val(m[2]) and oid in row['ids'] for row in plan['collections']):
        raise ExportUnavailable('Stored object is absent from its native parent collection')
    native_identity.common_identity(s.Parser(image[oid].decode('utf-8-sig')).documents(),oid,s.val(m[9]))
    return parent


def adopted_template(kind, oid, body):
    """Select the extension exporter from the native adoption registration."""

    if metadata_structure.xml_name(kind) not in ('CommonTemplate','Template'):
        return False
    from crs_tools.changes import extension_property_states

    state=extension_property_states.native_state(body,oid)
    return state is not None and state[3].get(extension_property_states.STATE_IDS['Template']) in ('0','3')


def adopted_resource_codec(kind,oid,body):
    if adopted_template(kind,oid,body):
        return 'Template'
    if kind=='XDTOPackage':
        from crs_tools.changes import extension_property_states

        if extension_property_states.native_state(body,oid) is not None:
            return 'RawBinary'
    return None


def stored_extension_scope(image, frames, oid, platform):
    """Verify ownership and project the extension to the available bodies."""
    return project_extension_scope(image,frames,{oid},platform)


def project_extension_scope(image,frames,children,platform):
    from crs_tools.metadata import native_collections

    parents={stored_parent(image,frames,key,platform) for key in children}
    root,=(key for key,frame in frames.items() if s.val(frame[3])==s.ZERO)
    labels=metadata_identifiers.class_labels()
    # A boundary subsystem may itself register descendants outside this projection.
    parents.update(key for key in children if labels[s.val(frames[key][2])]=='Subsystem')
    projected={key:native_collections.project_members(
        image[key],key,labels[s.val(frames[key][2])],platform,image,include_extension=True)
        for key in parents|{root}}
    return root,projected


def metadata_path(frames,oid):
    """Canonical whole XML path from the same proven ownership selector."""
    name=metadata_name(frames,oid)
    if name=='Configuration':return 'Configuration.xml'
    parts=name.split('.')
    return '/'.join(metadata_structure.folder(parts[pos])+'/'+parts[pos+1] for pos in range(0,len(parts),2))+'.xml'


def native_rows(image,metadata,records,oid):
    """Build diagnostic row service records around verified bodies and identities."""
    if oid not in metadata:raise ValueError('Selected snapshot missing from context')
    roots=[key for key,m in metadata.items() if s.val(m[3])==s.ZERO]
    if len(roots)!=1:raise ExportUnavailable('Selected export requires one configuration root snapshot')
    root=roots[0];selected=metadata_name(metadata,oid)
    image['root'] = s.text_bytes([[s.atom(2), s.atom(root)]])
    image['version'] = b'{216,0}'
    image['versions'] = cf_versions.service_versions(image, records)
    return image, selected


def lookup_assets(image,frames):
    """Keep actual named-value rows, never extra output assets."""
    labels=metadata_identifiers.class_labels();result=set()
    for name in image:
        owner,separator,suffix=name.partition('.')
        if not separator or owner not in frames:continue
        kind=labels.get(s.val(frames[owner][2]))
        if kind is not None and native_streams.routes(kind).get('.'+suffix,{}).get('codec')=='Predefined':result.add(name)
    return result


def root_standalone(body, metadata, platform):
    """Find the standalone record in the verified common configuration feature."""
    streams={s.val(value) for value in metadata[11][1::2]}
    standalone={name for name in streams if name.endswith('.f')}
    if not standalone:return None
    root=s.val(metadata[1]);reader=native_configuration_reader
    docs=s.Parser(body.decode('utf-8-sig')).documents()
    feature=reader.contained_objects(docs,root,platform)[reader.ROOT_FEATURE_CLASS]
    key=feature+'.f'
    if standalone!={key} or feature not in native_streams.identities(metadata):
        raise ExportUnavailable('Standalone record has an unverified configuration owner')
    return key


def qualify_subsystem_forms(raw, oid, image, frames, platform):
    from crs_tools.changes import partial_subsystem_content

    def resolve(target):
        label = metadata_identifiers.class_labels().get(s.val(frames[target][2]),'') if target in frames else ''
        if not label.endswith('Form') or label=='CommonForm':
            return None
        selector = metadata_name(frames,target)
        current = target
        while s.val(frames[current][3])!=s.ZERO:
            current = stored_parent(image,frames,current,platform)
        return selector

    return partial_subsystem_content.qualify_form_references(raw,lambda:image[oid],resolve)


def external_source_proof_image(image, frames, oid, platform):
    """Keep the selected branch and its dependencies in a temporary export image."""
    from crs_tools.metadata import native_collections

    root = s.val(frames[oid][3])
    cls = metadata_identifiers.class_id('ExternalDataSource')
    if s.val(frames[oid][2]) != cls or root not in image or root not in frames or s.val(frames[root][3]) != s.ZERO:
        raise ValueError('Scoped external data source has no verified configuration owner')
    _, groups, _ = native_collections.groups(image[root],root,'Configuration',platform,{cls})
    peers = set(groups.get(cls,()))
    if oid not in peers:
        raise ValueError('External data source is absent from the native root registration')

    def closure(seeds, *, references=False):
        visiting = list(seeds)
        visited = set()
        while visiting:
            key = visiting.pop()
            if key in visited or key == root:
                continue
            visited.add(key)
            if key not in frames:
                continue
            frame = frames[key]
            visiting.extend(child for child,_ in metadata_context.children(frame))
            if references:
                visiting.extend(s.metadata_relations(frame[14]))
                visiting.append(s.val(frame[3]))
        return visited

    required = closure({oid},references=True)
    omitted = set()
    for peer in peers-{oid}:
        branch = closure({peer})
        if peer in image:
            _, members, _ = native_collections.groups(image[peer],peer,'ExternalDataSource',platform)
            branch.update(closure(child for children in members.values() for child in children))
        if branch.difference(image) and required.isdisjoint(branch):
            omitted.update(branch)
    if not omitted:
        return image
    owners = set(omitted)
    for key in omitted&frames.keys():
        owners.update(native_streams.identities(frames[key]))
    projected = {name:raw for name,raw in image.items() if name.partition('.')[0] not in owners}
    projected[root] = native_collections.project_root_members(image[root],root,platform,projected)
    return projected


def export(executable, platform, snapshots, oid, work, *, overrides=None, verify_form_owner=False,declaration_only=False,selected_assets=None,diagnostic_verifier=None,current_read=False,owned_assets_only=False,exclude_owned_assets=(),allow_external_source_projection=False):
    ibcmd_runtime.require(executable)
    compiler_platform=platform_profiles.compiler_version(platform)
    supplied = snapshots.get('descriptions', {}) if isinstance(snapshots, dict) else {}
    native_input=snapshots.get('_native_input') if isinstance(snapshots,dict) else None
    snapshots = snapshots['snapshots'] if isinstance(snapshots, dict) else snapshots
    scoped_assets=None if selected_assets is None else set(selected_assets)
    if native_input is None:
        native_input=snapshot_rows(snapshots,oid,declaration_only=declaration_only or scoped_assets is not None)
    frames={key:docs[0] for key,docs in native_input['objects'].items()}
    records={key:row for key,row in native_input['versions'].items() if key in native_input['image']}
    image,selected=native_rows(dict(native_input['image']),frames,records,oid)
    kind = selected.split('.')[-2] if '.' in selected else selected
    # A compiled projection can mix retained and newly generated version encodings.
    owned_streams = {name for name, _ in repository_metadata.stream_values(frames[oid][11])}
    read_root=current_read and selected=='Configuration' and not declaration_only
    standalone=None
    if read_root and scoped_assets is None:
        standalone=root_standalone(image[oid],frames[oid],platform)
        scoped_assets=owned_streams
    if declaration_only:
        # A previously read typed resource may need dependencies whose
        # declarations are not loaded yet. Do not ask the compiler to decode
        # that unrelated payload while discovering those declarations.
        # A stored template declaration needs its owner's registration, not its named values.
        support=set() if kind=='Template' else lookup_assets(image,frames)
        if selected.startswith('ExternalDataSource.') and '.Form.' in selected:
            support.add(oid+'.0')
        image={name:raw for name,raw in image.items() if '.' not in name or name in support}
    excluded=set(exclude_owned_assets)
    if excluded and not owned_assets_only:
        raise ValueError('Excluded native assets require a whole owned export')
    if owned_assets_only:
        # The verified native descriptor, rather than compiler discovery, defines
        # the complete set of assets expected from the selected owner.
        scoped_assets=owned_streams
        if not excluded <= scoped_assets:
            raise ValueError('Excluded native assets are absent from selected owner')
        scoped_assets=scoped_assets-excluded
    if scoped_assets is not None:
        if declaration_only or not scoped_assets<=image.keys():raise ValueError('Missing selected native assets')
        form=metadata_identifiers.class_labels().get(s.val(frames[oid][2]),'').endswith('Form')
        support={oid+'.0'} if form and oid+'.0' in image else set()
        support.update(lookup_assets(image,frames))
        readable=(scoped_assets|support)-excluded
        image={name:raw for name,raw in image.items() if '.' not in name or name in readable}
    if overrides:
        if not overrides.keys()<=image.keys() or any(not isinstance(raw,bytes) for raw in overrides.values()):
            raise ValueError('Invalid selected export record overrides')
        image.update(overrides)
    descriptions = {key:dict(class_id=s.val(m[2]),parent_id=s.val(m[3]),name=s.val(m[9])) for key,m in frames.items()}
    for key, value in supplied.items():
        if key in descriptions and descriptions[key] != value: raise ValueError('Context names differ from snapshot metadata')
        descriptions[key] = value
    context_plan = object_view_context.plan(image[oid], oid, kind, platform)
    external_family = 'metadata_source.externaldatasource.malformed.canonical_empty_family'

    def qualify_references(files):
        if kind=='Subsystem':
            path=metadata_path(frames,oid)
            files[path]=qualify_subsystem_forms(files[path],oid,image,frames,platform)
        if kind=='ExternalDataSource':
            from crs_tools.changes import external_function_types

            path=metadata_path(frames,oid)
            files[path]=external_function_types.recover(files[path],oid,lambda:image[oid],
                lambda wanted:external_function_types.record_aliases(wanted,frames,image,platform,lambda key:metadata_name(frames,key)))
        if kind in ('Form','CommonForm'):
            path=metadata_path(frames,oid).removesuffix('.xml')+'/Ext/Form.xml'
            if path in files and oid+'.0' in image:
                from crs_tools.changes import external_form_types
                from crs_tools.formats.cf_records import root_identity

                root=str(root_identity(image['root']))
                files[path]=external_form_types.recover_addressed(files[path],image[oid+'.0'],image,root,platform)
        return files

    def cf_fragment(keys,*,project_root=False,exact_streams=(),inverse_streams=(),declarations=None,temporary_rows=None,
                    extension_root=None):
        from crs_tools.ibcmd import Driver
        from crs_tools.exports import scoped_cf_export
        export_image=image if temporary_rows is None else {**image,**temporary_rows}
        if allow_external_source_projection and kind=='ExternalDataSource':
            export_image=external_source_proof_image(export_image,frames,oid,platform)
        files=scoped_cf_export.selected(executable,platform,export_image,oid,keys,context_plan,descriptions,
            kind=kind,definition=metadata_path(frames,oid),expected_name=s.val(frames[oid][9]) if kind!='Configuration' else None,
            project_root=project_root,exact_streams=exact_streams,inverse_streams=inverse_streams,declarations=declarations,
            extension_root=extension_root,compiler_factory=Driver)
        return qualify_references(files)

    layout_key=oid+'.0'
    adopted=adopted_resource_codec(kind,oid,image[oid])
    if adopted:
        from crs_tools.changes import extension_property_states

        try:
            root,temporary=stored_extension_scope(image,frames,oid,platform)
            keys=set() if declaration_only else (owned_streams if scoped_assets is None else scoped_assets)
            if adopted=='RawBinary':
                if owned_streams-{layout_key}:
                    raise ValueError('Unknown native stream in the adopted XDTO inventory')
                if layout_key in owned_streams-keys:
                    if layout_key in image:
                        raise ValueError('Unselected XDTO schema is still present in the compiler scope')
                    docs,common,_,_=extension_property_states.native_state(image[oid],oid)
                    temporary[oid]=extension_property_states.write_states(
                        docs,common,{extension_property_states.XDTO_PACKAGE_STATE:None})
            files=cf_fragment(keys,temporary_rows=temporary,extension_root=root,
                              exact_streams=keys if adopted=='RawBinary' else ())
            path=metadata_path(frames,oid)
            name=s.val(frames[oid][9])
            if adopted=='RawBinary':
                extension_property_states.verified_xdto_state(files[path],image[oid],oid,name,kind,layout_key in owned_streams)
            else:
                record=dict(id=oid,name=name,kind=kind,node=E.fromstring(files[path])[0])
                extension_property_states.verify_template_override(record,image[oid],layout_key in owned_streams,platform)
            return files
        except ValueError as error:
            label='XDTO package' if adopted=='RawBinary' else 'template'
            raise ExportUnavailable('Compiler cannot verify the adopted '+label+' fragment: '+str(error)) from error

    if kind=='Task' or selected.startswith('Task.') and kind=='Template':
        from crs_tools.exports.task_template_export import project

        try:
            owner=oid if kind=='Task' else owned_template_parent(image,frames,oid,platform)
            projected=project(image[owner],owner)
            if projected is not None:
                stored_parent(image,frames,owner,platform)
                keys=set() if declaration_only else (scoped_assets if scoped_assets is not None else
                    owned_streams)
                temporary={oid:projected[0]} if kind=='Task' else None
                return cf_fragment(keys,temporary_rows=temporary)
        except ValueError as error:
            raise ExportUnavailable('Compiler cannot verify the Task template fragment: '+str(error)) from error

    if kind in ('Constant', 'ExchangePlan', 'DataProcessor', 'ChartOfCharacteristicTypes', 'Catalog', 'Document'):
        from crs_tools.exports import native_export_recovery

        try:
            projected = native_export_recovery.declaration_projection(image[oid], oid, kind)
        except ValueError:
            projected = None
        if projected is not None:
            try:
                stored_parent(image, frames, oid, platform)
                keys = set() if declaration_only else (owned_streams
                                                      if scoped_assets is None else scoped_assets)
                return cf_fragment(keys)
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the scoped declaration: ' + str(error)) from error

    if (not declaration_only and kind in ('Template','CommonTemplate') and layout_key in image
            and (scoped_assets is None or layout_key in scoped_assets)):
        from crs_tools.exports import native_export_recovery

        try:
            recoverable = native_export_recovery.can_recover(
                native_streams.template_content_code(kind,image[oid]),image[layout_key])
        except ValueError:
            recoverable = False
        if recoverable:
            try:
                stored_parent(image,frames,oid,platform)
                keys=owned_streams if scoped_assets is None else scoped_assets
                return cf_fragment(keys)
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the scoped template: '+str(error)) from error

    if (not declaration_only and kind in ('Form','CommonForm') and layout_key in image
            and (scoped_assets is None or layout_key in scoped_assets)):
        from crs_tools.changes.form_conditional_appearance import has_verified_rules
        from crs_tools.changes.form_layout_properties import UnknownNativeValue, has_explicit_native
        from crs_tools.exports.legacy_form_visual_export import UnverifiedLegacyLayout, project, project_column_groups
        from crs_tools.metadata.forms.native_form_reader import adopted_layout

        try:
            inherited=adopted_layout(image[layout_key]) is not None
            legacy_layout=project(image[layout_key],strict=True)
            scoped_layout=(legacy_layout is None and platform_profiles.legacy(platform)
                           and (has_explicit_native(image[layout_key]) or has_verified_rules(image[layout_key])
                                or bool(project_column_groups(image[layout_key])[1])))
        except (UnverifiedLegacyLayout,UnknownNativeValue) as error:
            raise ExportUnavailable('Compiler cannot verify the managed form layout: '+str(error)) from error
        if inherited or legacy_layout is not None or scoped_layout:
            from crs_tools.metadata import native_collections

            keys=owned_streams if scoped_assets is None else scoped_assets
            owner=stored_parent(image,frames,oid,platform)
            root,=(key for key,frame in frames.items() if s.val(frame[3])==s.ZERO)
            labels=metadata_identifiers.class_labels()
            temporary={key:native_collections.project_members(
                image[key],key,labels[s.val(frames[key][2])],platform,image,include_extension=inherited)
                for key in {owner,root}}
            try:
                return cf_fragment(keys,temporary_rows=temporary)
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the managed form layout: '+str(error)) from error

    if selected.startswith('ExternalDataSource.') and (kind in ('Table','Cube','DimensionTable','Form')
            or kind=='ExternalDataSource' and declaration_only):
        from crs_tools.metadata import native_collections

        parent=oid
        while s.val(frames[parent][3])!=s.ZERO:
            parent=stored_parent(image,frames,parent,platform)
        labels=metadata_identifiers.class_labels()
        temporary={}
        for key in frames.keys() & image.keys():
            cls=labels.get(s.val(frames[key][2]))
            if cls in ('Configuration','ExternalDataSource','Table','Cube','DimensionTable'):
                temporary[key]=native_collections.project_members(image[key],key,cls,platform,image)
        keys=set() if declaration_only else (scoped_assets if scoped_assets is not None
            else owned_streams)
        try:
            return cf_fragment(keys,temporary_rows=temporary)
        except ValueError as error:
            raise ExportUnavailable('Compiler cannot verify the external data source fragment: '+str(error)) from error

    if owned_assets_only and kind=='Form':
        stored_parent(image,frames,oid,platform)
        try:
            return cf_fragment(scoped_assets)
        except ValueError as error:
            raise ExportUnavailable('Compiler cannot verify the owned form fragment: '+str(error)) from error

    def external_source_projection():
        from crs_tools.metadata.native_collections import project_members

        return {oid: project_members(image[oid], oid, kind, platform, set())}

    if kind in ('FunctionalOption','FunctionalOptionsParameter'):
        # The selected row exporter can omit named references in options
        # and references to embedded register dimensions in parameters.
        if s.metadata_relations(frames[oid][14]).keys()-image.keys():
            raise ExportUnavailable('Functional option or parameter reference bodies are missing')
        return cf_fragment(scoped_assets or ())

    if kind=='ChartOfAccounts':
        from crs_tools.exports import chart_flag_export
        from crs_tools.changes import zero_subkonto_predefined

        keys=scoped_assets
        if keys is None:
            keys=set() if declaration_only else owned_streams
        accounts=oid+zero_subkonto_predefined.SUFFIX
        projected_accounts=(accounts in keys and accounts in image and
            zero_subkonto_predefined.needs_projection(image[oid],image[accounts],oid,platform))
        if projected_accounts or chart_flag_export.try_project(image[oid],oid,platform) is not None:
            if not keys<=image.keys():
                raise ExportUnavailable('Missing native assets for scoped chart export')
            try:
                return cf_fragment(keys)
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the scoped chart: '+str(error)) from error

    if kind=='ChartOfCalculationTypes' and not declaration_only:
        from crs_tools.metadata import native_predefined_reader

        key=oid+native_predefined_reader.FAMILIES[kind][1]
        keys=owned_streams if scoped_assets is None else scoped_assets
        if key in keys and key in image and native_predefined_reader.calculation_references(image[key]):
            if not keys<=image.keys():raise ExportUnavailable('Missing native assets for scoped calculation export')
            return cf_fragment(keys)

    if not declaration_only:
        from crs_tools.exports import projected_index_export

        route=projected_index_export.ROUTES.get(kind)
        keys=owned_streams if scoped_assets is None else scoped_assets
        if route is not None and oid+route[0] in keys:
            if not keys<=image.keys():raise ExportUnavailable('Missing native assets for scoped additional index export')
            return cf_fragment(keys)

    if scoped_assets is not None and (
            kind=='Configuration' and (read_root or any(native_streams.routes(kind).get('.'+key.partition('.')[2],{}).get('codec')
                in ('HomePageWorkArea','ClientApplicationInterface','StandaloneContent','CommandInterface','Picture') for key in scoped_assets))
            or kind=='AccumulationRegister' and oid+'.3' in scoped_assets):
        # Full CF discovery uses the same rows and resolves aggregate names.
        # The root needs only the registrations with available bodies for this export.
        files=cf_fragment(scoped_assets,project_root=kind=='Configuration')
        if standalone is not None:
            path=standalone_exchange.PATH
            files[path]=standalone_exchange.restore_settings(files[path],image[standalone],oid,context_plan['collections'],descriptions)
        return files
    if kind=='Subsystem' and selected.count('.')>=3 and (declaration_only or scoped_assets is not None):
        # A selected subsystem can be exported relative to its own subtree.
        # The scoped CF instead verifies the declaration under its real ancestors.
        try:
            stored_parent(image,frames,oid,platform)
            return cf_fragment(scoped_assets or ())
        except ValueError:
            pass

    parent=owned_template_parent(image,frames,oid,platform)
    converter_oid=parent if parent is not None else oid
    converter_selected=metadata_name(frames,converter_oid)
    source = work/'rows'; target = work/'xml'; source.mkdir(parents=True)
    for name, raw in image.items():
        # All native names are UUIDs with optional suffixes, or service names.
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or name in ('.', '..'):
            raise ValueError('Unsafe native row name')
        (source/(name+'__part0.bin')).write_bytes(s.compress(raw))
    # objects export is explicitly a diagnostic/partial converter in ibcmd-rs.
    # Require independent scoped asset coverage before accepting its file map.
    try:
        checked = subprocess.run([str(executable), 'mssql-dump-config', '--rows-dir', str(source),
                                  '--output-dir', str(work/'validation'), '--object', converter_selected,
                                  '--extract-metadata-xml', '--extract-module-text', '--no-binary-rows',
                                  '--platform', compiler_platform],
                                 capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ExportUnavailable('ibcmd selected-object validation timed out') from None
    if checked.returncode:
        raise ExportUnavailable('ibcmd rejected complete source assets: '+
                                (checked.stderr or checked.stdout).decode('utf-8', errors='replace')[:2000])
    try: validation = json.loads(checked.stdout.decode('utf-8-sig'))
    except (ValueError, UnicodeError): raise ExportUnavailable('Invalid ibcmd validation report') from None
    tables = validation.get('tables', [])
    if len(tables) != 1: raise ExportUnavailable('Missing scoped compiler coverage')
    coverage = tables[0].get('source_assets', {})
    inventory = tables[0].get('metadata_root_inventory', {})
    template_misses=set()
    affected_rows=coverage.get('affected_assets',[])
    family_code='source_asset.discovery.metadata_decode_miss.family'
    if (converter_oid==oid and len(affected_rows)==1 and coverage.get('status')=='unknown'
            and coverage.get('reasons')=={family_code:1} and coverage.get('missing')==1
            and type(coverage.get('emitted')) is int and coverage.get('expected')==coverage['emitted']+1
            and not any(coverage.get(key,0) for key in ('opaque','opaque_property_count'))
            and inventory.get('expected')==inventory.get('emitted')==inventory.get('missing')==0
            and not inventory.get('entries')):
        missing=affected_rows[0]
        if (missing.get('source_row_id'),missing.get('code'),missing.get('classification'))==(
                oid,family_code,'source_asset_candidate_missing'):
            keys=scoped_assets if scoped_assets is not None else set()
            if scoped_assets is None and not declaration_only:
                keys=owned_streams
            if not keys<=image.keys():raise ExportUnavailable('Missing native assets for scoped CF export')
            if kind == 'ExternalDataSource':
                try:
                    return cf_fragment(keys, temporary_rows=external_source_projection())
                except ValueError as error:
                    raise ExportUnavailable('Compiler cannot verify the external data source fragment: ' + str(error)) from error
            return cf_fragment(keys,project_root=kind=='Configuration')
    # A selected Help stream can produce a discovery warning without
    # increasing the number of missing declarations in the same report.
    # Its index and exact page/attachment bytes are checked below.
    help_rows=[row for row in affected_rows if scoped_assets is not None
        and row.get('source_row_id') in scoped_assets
        and row.get('code') in ('source_asset.discovery.form_help_decoder_failed','source_asset.discovery.help_decoder_failed')
        and row.get('classification')=='source_asset_candidate_missing'
        and row['source_row_id'].partition('.')[0]==oid
        and native_streams.routes(kind).get('.'+row['source_row_id'].partition('.')[2],{}).get('codec')=='Help']
    help_proofs={row['source_row_id'] for row in help_rows}
    for row in affected_rows:
        key=row.get('source_row_id')
        if row.get('code')==family_code and row.get('classification')=='source_asset_candidate_missing' and key in image and key in frames:
            if owned_template_parent(image,frames,key,platform) is not None:template_misses.add(key)
    expected_reasons=Counter(row['code'] for row in help_rows)
    expected_reasons[family_code]=len(template_misses)
    template_discovery_complete=(bool(template_misses) and len(affected_rows)==len(template_misses)+len(help_rows)
        and coverage.get('reasons')==expected_reasons and coverage.get('missing')==len(template_misses)
        and coverage.get('expected')==coverage.get('emitted',0)+len(template_misses)
        and not any(coverage.get(key,0) for key in ('opaque','opaque_property_count')))
    # A stream is selected by its full name, but its declaration is diagnosed
    # by UUID even when the converter was invoked on the template's parent.
    if declaration_only or scoped_assets is not None:
        owner_diagnostics=[row for row in affected_rows if row.get('source_row_id')==oid]
        if owner_diagnostics:
            if parent is not None:
                proven=template_discovery_complete and oid in template_misses
            else:
                proven=(len(owner_diagnostics)==1 and owner_diagnostics[0].get('code')==family_code
                    and owner_diagnostics[0].get('classification')=='source_asset_candidate_missing'
                    and coverage.get('reasons',{}).get(family_code)==1)
            if not proven:
                raise ExportUnavailable('Compiler cannot render the complete scoped metadata declaration: unexpected diagnostics')
    owner_verified=False
    owner_code='source_asset.form_owner_resolution.uncertain'
    owner_rows=[row for row in affected_rows if row.get('code')==owner_code]
    # Scoped diagnostics can also report an unrequested sibling form.
    scoped_owner_rows=([row for row in owner_rows if row.get('source_row_id') in scoped_assets|{oid+'.0'}]
                       if scoped_assets is not None else owner_rows)
    if (verify_form_owner and coverage.get('status')=='unknown'
            and len(scoped_owner_rows)==1 and len(owner_rows)==len(affected_rows)
            and coverage.get('reasons')=={owner_code:len(owner_rows)}):
        from crs_tools.metadata import native_identity
        from crs_tools.repository import metadata_context
        selected_meta=frames[oid];parent=s.val(selected_meta[3])
        selected_kind=metadata_identifiers.class_labels().get(s.val(selected_meta[2]),'')
        declared=[]
        if parent in frames:
            parent_kind=metadata_identifiers.class_labels().get(s.val(frames[parent][2]),'')
            parent_plan=object_view_context.plan(image[parent],parent,parent_kind,platform,include_extension=True)
            declared=[(key,row['class_id']) for row in parent_plan['collections'] for key in row['ids']]
        if (selected_kind.endswith('Form') and parent in frames
                and (oid,s.val(selected_meta[2])) in declared):
            native_identity.common_identity(s.Parser(image[oid].decode('utf-8-sig')).documents(),oid,s.val(selected_meta[9]))
            owner_verified=scoped_owner_rows[0].get('source_row_id')==oid+'.0'
    if not declaration_only and scoped_assets is None and not template_discovery_complete and ((not owner_verified and (coverage.get('status') != 'complete' or coverage.get('candidate_set_complete') is not True))
            or not isinstance(coverage.get('expected'), int) or coverage.get('expected') != coverage.get('emitted')
            or any(coverage.get(key, 0) for key in ('opaque', 'missing', 'opaque_property_count'))):
        raise ExportUnavailable('Compiler reports incomplete selected source assets')
    roundtrip_proofs=set()
    if scoped_assets is not None:
        affected=[row for row in affected_rows if row.get('source_row_id') in scoped_assets
            and row not in help_rows and not (owner_verified and row.get('code')=='source_asset.form_owner_resolution.uncertain')]
        if diagnostic_verifier is not None:
            reversible={'source_asset.discovery.predefined_data_decoder_failed':'Predefined',
                'source_asset.discovery.role_rights_decoder_failed':'Rights',
                'source_asset.discovery.command_interface_decoder_failed':'CommandInterface'}
            reversible_rows=[row for row in affected
                if row.get('code') in reversible
                and row.get('classification')=='source_asset_candidate_missing'
                and row.get('source_row_id','').partition('.')[0]==oid
                and native_streams.routes(kind).get('.'+row['source_row_id'].partition('.')[2],{}).get('codec')==reversible[row['code']]]
            roundtrip_proofs={row['source_row_id'] for row in reversible_rows}
            affected=[row for row in affected if row not in reversible_rows]
        if coverage.get('opaque_property_count',0):
            raise ExportUnavailable('Compiler reports unsupported properties in requested native assets')
        if affected:
            raise UnexportableAssets(row['source_row_id'] for row in affected)

    inventory_children=set()
    def verified_fragment(*,project_root=False,temporary_rows=None):
        declarations={key:(metadata_path(frames,key),metadata_name(frames,key).split('.')[-2],s.val(frames[key][9]))
                      for key in (template_misses|inventory_children)-{oid}}
        files=cf_fragment(scoped_assets or (),project_root=project_root,exact_streams=help_proofs,
                          inverse_streams=roundtrip_proofs,declarations=declarations,temporary_rows=temporary_rows)
        if roundtrip_proofs:diagnostic_verifier(files,roundtrip_proofs)
        return files

    if declaration_only or scoped_assets is not None:
        root_complete=(inventory.get('expected')==1 and inventory.get('emitted')==1)
        entries=inventory.get('entries',[])
        # Root discovery can count an owned form as another root family.
        # Admit it only through actual native ownership and the complete
        # UUID/name/class/path declaration checked after objects export.
        if (type(inventory.get('expected')) is int and inventory['expected']>1 and inventory['expected']==inventory.get('emitted')==len(entries)
                and len({row.get('uuid') for row in entries})==len(entries)
                and sum(row.get('uuid')==converter_oid for row in entries)==1):
            for row in entries:
                key=row.get('uuid')
                if key==converter_oid:continue
                child=key;visited=set()
                while child!=converter_oid:
                    if child in visited or child not in frames:raise ExportUnavailable('Compiler inventory is outside selected ownership')
                    visited.add(child);child=stored_parent(image,frames,child,platform)
                if row.get('emitted_path','').replace('\\','/')!=metadata_path(frames,key):
                    raise ExportUnavailable('Compiler inventory path differs from stored ownership')
                inventory_children.add(key)
            root_complete=bool(inventory_children)
        # The root inventory intentionally excludes stored owned Form/Template
        # definitions. Their scoped metadata count and the UUID-bearing XML
        # returned below must prove the declaration instead.
        owned_complete=(converter_selected.count('.')>=3 and inventory.get('expected')==0
            and inventory.get('emitted')==0 and tables[0].get('metadata_xml_rows')==1)
        if (inventory.get('candidate_set_complete') is not True and not template_discovery_complete) or inventory.get('missing')!=0 or not (root_complete or owned_complete):
            diagnostic=next((row.get('diagnostic') or {} for row in inventory.get('entries',[])
                if row.get('uuid')==converter_oid and not row.get('emitted_path')), {})
            code=diagnostic.get('code')
            single_missing = (inventory.get('candidate_set_complete') is True
                              and inventory.get('expected') == inventory.get('missing') == 1 and inventory.get('emitted') == 0)
            filter_content_context=(code=='metadata_source.filtercriterion.unresolved.filter_criterion_resolver'
                    and diagnostic.get('collection_role')=='content' and diagnostic.get('structural_signature')=='missing_reference'
                    and diagnostic.get('reference_uuid') in context_plan.get('feature_references',()))
            filter_type_context=(code in ('metadata_source.filtercriterion.invariant.filter_criterion_resolver',
                                          'metadata_source.filtercriterion.unresolved.filter_criterion_resolver')
                    and diagnostic.get('collection_role')=='pattern'
                    and diagnostic.get('structural_signature') in ('invalid_reference','missing_reference'))
            if single_missing and kind=='FilterCriterion' and (filter_content_context or filter_type_context):
                try:
                    return verified_fragment()
                except ValueError as error:
                    raise ExportUnavailable('Compiler cannot verify the filter criterion fragment: '+str(error)) from error
            if single_missing and kind == 'ExternalDataSource' and code == external_family:
                children = {child for group in context_plan['collections'] for child in group['ids']}
                if children or allow_external_source_projection:
                    try:
                        return verified_fragment(temporary_rows=external_source_projection())
                    except ValueError as error:
                        raise ExportUnavailable('Compiler cannot verify the external data source fragment: ' + str(error)) from error
            empty_option_diagnostics = {
                'Configuration': ('metadata_source.unknown.malformed.legacy_option_none',
                                  'metadata_source.unknown.unknown.legacy_option_none'),
                'SettingsStorage': ('metadata_source.settingsstorage.unknown.legacy_option_none',),
            }.get(kind, ())
            interface_pair=(kind=='Configuration'
                            and code=='metadata_source.configuration.malformed.interface_compatibility_pair'
                            and diagnostic.get('structural_signature')=='unknown_v76_interface_pair')
            if single_missing and (code in empty_option_diagnostics or interface_pair):
                try:
                    if kind=='Configuration':
                        return verified_fragment(project_root=True)
                    form_names={child:metadata_name(frames,child)
                        for row in context_plan['collections'] if row['tag']=='Form'
                        for child in row['ids'] if child in frames
                        and (s.val(frames[child][2]),s.val(frames[child][3]))==(row['class_id'],oid)}
                    projected,roles=native_form_roles.project_settings_storage_for_export(image[oid],form_names)
                    files=verified_fragment(temporary_rows={oid:projected})
                    path=metadata_path(frames,oid)
                    files[path]=native_form_roles.restore_settings_storage_export(files[path],roles)
                    return files
                except ValueError as error:
                    raise ExportUnavailable('Compiler cannot render the scoped metadata fragment: '+code+': '+str(error)) from error
            raise ExportUnavailable('Compiler cannot render the complete scoped metadata declaration'+(': '+str(code) if code else ''))
    for row in inventory.get('entries', []):
        if row.get('uuid') == converter_oid and not row.get('emitted_path'):
            diagnostic = row.get('diagnostic') or {}
            raise ExportUnavailable('Compiler cannot render selected XML: '+diagnostic.get('code', 'unknown'))
    if kind=='Role' and roundtrip_proofs:
        # The selected exporter can return a Rights.xml without entries for
        # inline fields. CF discovery resolves them from the addressed bodies.
        return verified_fragment()
    try:
        result = subprocess.run([str(executable), 'objects', 'export', '--rows-dir', str(source),
                                 '--target-dir', str(target), '--object', converter_selected, '--platform', compiler_platform],
                                capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise ExportUnavailable('ibcmd selected-object export timed out') from None
    if result.returncode:
        if (allow_external_source_projection and kind=='ExternalDataSource' and scoped_assets is not None
                and external_family.encode('ascii') in result.stderr):
            try:
                return verified_fragment(temporary_rows=external_source_projection())
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the external data source fragment: ' + str(error)) from error
        if ((declaration_only or scoped_assets is not None)
                and b'selected source asset conversion is incomplete:' in result.stderr):
            try:
                return verified_fragment()
            except OmittedPredefinedExport:
                raise
            except ValueError as error:
                raise ExportUnavailable('Compiler cannot verify the scoped resource fragment: '+str(error)) from error
        message = (result.stderr or result.stdout).decode('utf-8', errors='replace')[:2000]
        raise ExportUnavailable('ibcmd selected-object export rejected: '+message)
    try: report = json.loads(result.stdout.decode('utf-8-sig'))
    except (ValueError, UnicodeError): raise ExportUnavailable('Invalid ibcmd object export report') from None
    objects = report.get('objects', [])
    if len(objects) != 1 or objects[0].get('object') != converter_selected:
        raise ExportUnavailable('ibcmd did not export the selected object')
    files = {}; total = 0; found = False;proven_declarations=set();required_declarations=template_misses|inventory_children
    for name in objects[0].get('written', []):
        path = target/name
        if Path(name).is_absolute() or '..' in Path(name).parts or target.resolve() not in path.resolve().parents or path.is_symlink():
            raise ValueError('Unsafe compiler output path')
        if not path.is_file() or path.stat().st_size > limits.get('export_file_bytes'):
            raise ExportUnavailable('Missing or oversized compiler file')
        raw = path.read_bytes(); total += len(raw)
        if total > limits.get('export_total_bytes'): raise ValueError('Oversized selected export')
        if not declaration_only:files[name.replace('\\', '/')] = raw
        if xml_compare.xml_source_file(name):
            xml_namespaces.check_declarations(raw, 'DOCTYPE is unsupported', forbid_entities=False)
            node = E.fromstring(raw)
            for child in node if node.tag=='{http://v8.1c.ru/8.3/MDClasses}MetaDataObject' else ():
                key=child.get('uuid')
                if key in required_declarations:
                    if name.replace('\\','/')!=metadata_path(frames,key):
                        raise ExportUnavailable('Stored compiler declaration differs from native path')
                    try:declaration_node(node,key,metadata_name(frames,key).split('.')[-2],s.val(frames[key][9]))
                    except ValueError as error:raise ExportUnavailable(str(error)) from None
                    if key in proven_declarations:raise ExportUnavailable('Duplicate stored compiler declaration')
                    proven_declarations.add(key)
            if node.tag.endswith('}MetaDataObject') and any(child.get('uuid') == oid for child in node):
                try: files[name.replace('\\', '/')] = object_view_context.bind_children(raw, oid, context_plan['collections'], descriptions)
                except ValueError as error: raise ExportUnavailable(str(error)) from None
                found = True
    if required_declarations-proven_declarations:raise ExportUnavailable('Compiler omitted a proven owned template declaration or stored child')
    if not found: raise ExportUnavailable('Selected UUID missing from compiler XML')
    if parent is not None and not declaration_only:
        definition=next(name for name,raw in files.items() if xml_compare.xml_source_file(name) and E.fromstring(raw).tag.endswith('}MetaDataObject')
            and any(child.get('uuid')==oid for child in E.fromstring(raw)))
        files={name:raw for name,raw in files.items() if name==definition or name.startswith(definition[:-4]+'/')}
    if (owner_verified and not declaration_only) or scoped_assets is not None:
        from crs_tools.exports import export_coverage
        definition=next(name for name,raw in files.items() if xml_compare.xml_source_file(name) and E.fromstring(raw).tag.endswith('}MetaDataObject')
                        and any(child.get('uuid')==oid for child in E.fromstring(raw)))
        node=next(child for child in E.fromstring(files[definition]) if child.get('uuid')==oid)
        selected_kind=node.tag.rsplit('}',1)[-1]
        owned={key:raw for key,raw in image.items() if key==oid or (key in scoped_assets if scoped_assets is not None else key.startswith(oid+'.'))}
        # objects export can omit a module owned by a real inline/root feature.
        # Its text is independently readable from the source container. This
        # supplies only the known whole BSL file; it never writes native bytes.
        record=dict(id=oid,kind=selected_kind,path=definition,node=node)
        assets=native_asset_owners.asset_owners({oid:record})
        for key,raw in owned.items():
            identity,separator,suffix=key.partition('.');asset=assets.get(identity)
            if not separator or identity==oid or asset is None:continue
            route=native_streams.routes(asset['kind']).get('.'+suffix)
            if route is None or route['codec']!='Module':continue
            text=export_coverage._module(raw)
            if text is None:continue
            name=native_streams.export_path(asset,route);whole=text.encode('utf-8')
            if name in files:
                if not xml_compare.file_equal(name,files[name],whole):raise ExportUnavailable('Compiler changed source feature module: '+name)
            else:
                total+=len(whole)
                if len(whole)>limits.get('export_file_bytes') or total>limits.get('export_total_bytes'):raise ExportUnavailable('Oversized source feature module')
                files[name]=whole
        bindings=export_coverage.require_complete_export(owned,{oid:dict(id=oid,kind=selected_kind,path=definition,node=node)},files,exact_streams=help_proofs)
        if scoped_assets is not None:files={name:raw for name,raw in files.items() if name==definition or name in bindings}
    if roundtrip_proofs:diagnostic_verifier(files,roundtrip_proofs)
    if kind=='Form' and selected.startswith('ChartOfCalculationTypes.'):
        from crs_tools.exports import calculation_form_export

        layout=metadata_path(frames,oid).removesuffix('.xml')+'/Ext/Form.xml'
        if layout in files:
            def load_native():
                owner=stored_parent(image,frames,oid,platform)
                stream=image.get(oid+'.0')
                if stream is None:
                    raise ExportUnavailable('Calculation form native layout is missing')
                body=calculation_form_export.native_owner(image[owner],owner,oid,s.val(frames[owner][9]),platform)
                return body,stream

            try:files[layout]=calculation_form_export.recover(files[layout],load_native)
            except ValueError as error:
                raise ExportUnavailable('Cannot verify calculation form paths: '+str(error)) from error
    return qualify_references(files)


def metadata_declaration(files, oid):
    from crs_tools.formats.xml_qnames import MD
    declarations=[]
    for name,raw in files.items():
        if not xml_compare.xml_source_file(name):continue
        node=E.fromstring(raw)
        if node.tag==MD+'MetaDataObject' and len(node)==1 and node[0].get('uuid')==oid:
            declarations.append((name,node[0]))
    if len(declarations)!=1:raise ValueError('Selected file ownership requires one metadata declaration')
    return declarations[0]


def owned_files(files,oid):
    """A stored child's emitted declaration is context, not an owner's file."""
    from crs_tools.changes.native_owner_paths import child_paths

    name,node=metadata_declaration(files,oid)
    children={path for path,_ in child_paths(node,name).values()}
    return {path:raw for path,raw in files.items() if not any(path==child or path.startswith(child[:-4]+'/') for child in children)}


def properties(raw):
    if raw is None: return {}
    xml_namespaces.check_declarations(raw, 'DOCTYPE is unsupported', forbid_entities=False)
    result = {}; seen = set()
    def visit(node, path):
        if path in seen: raise ValueError('Ambiguous XML child identity')
        seen.add(path)
        for key, value in sorted(node.attrib.items()): result[path+'/@'+key] = value
        if not len(node): result[path] = node.text or ''
        counts = {}
        for child in node:
            tag = child.tag.rsplit('}', 1)[-1]; counts[tag] = counts.get(tag, 0)+1
            identity = next((key+'='+child.get(key) for key in ('uuid', 'id', 'name') if child.get(key) is not None), str(counts[tag]))
            visit(child, path+'/'+tag+'['+identity+']')
    root = E.fromstring(raw); visit(root, root.tag.rsplit('}', 1)[-1])
    return result


def compare(request):
    executable = Path(request['executable']).resolve()
    if not executable.is_file(): raise ValueError('Missing ibcmd executable')
    oid = str(uuid.UUID(request['object_id']))
    if request.get('before') is None and request.get('after') is None:
        raise ValueError('At least one snapshot side is required')
    cache = history_xml_cache.Cache.configured(executable, request['platform'], oid)
    sides = {}
    with tempfile.TemporaryDirectory(prefix='crs-object-view-') as directory:
        for side in ('before', 'after'):
            if request.get(side) is None: sides[side] = {}; continue
            source = request[side]
            def produce():
                return export(executable, request['platform'], source, oid, Path(directory)/side)
            try:
                sides[side] = cache.use(source, produce) if cache is not None else produce()
            except ExportUnavailable as error:
                return dict(status='unavailable', side=side, reason=str(error), representation='xml')
    files = []
    include_payloads = request.get('include_payloads', True)
    for name in sorted(set(sides['before']) | set(sides['after'])):
        before, after = sides['before'].get(name), sides['after'].get(name)
        if before == after: continue
        row = dict(path=name, **object_changes.comparison_record(before, after, name, include_payloads=include_payloads))
        if xml_compare.xml_source_file(name):
            left, right = properties(before), properties(after)
            row['properties'] = [dict(path=key, before=left.get(key), after=right.get(key))
                                 for key in sorted(set(left) | set(right)) if left.get(key) != right.get(key)]
        files.append(row)
    return dict(status='available', representation='xml', files=files)


def snapshot_context(oid, platform, body, metadata, streams):
    kind=metadata_identifiers.class_labels()[s.val(metadata[2])]
    relations=s.metadata_relations(metadata[14])
    result=object_view_context.plan(body,oid,kind,platform,relations=relations)
    resource_refs=set()
    if streams and kind.endswith('Template') and adopted_template(kind,oid,body):
        # The native descriptor already resolves style names and generated type
        # references to their stored provider objects, including weak links.
        resource_refs.update(relations)
    if kind=='ChartOfAccounts' and streams:
        from crs_tools.metadata import native_predefined_reader

        if oid+native_predefined_reader.FAMILIES[kind][1] in streams:
            provider=native_predefined_reader.account_dimension_owner(body,oid,platform)
            if provider is not None:result['predefined_resource_dependencies']=[provider]
    if kind=='ChartOfCalculationTypes' and streams:
        from crs_tools.metadata import native_predefined_reader

        key=oid+native_predefined_reader.FAMILIES[kind][1]
        if key in streams:
            providers=native_predefined_reader.calculation_references(s.inflate(streams[key]))-{oid}
            if providers:result['predefined_resource_dependencies']=sorted(providers)
    if streams and relations:
        from crs_tools.changes import metadata_references

        for suffix,route in native_streams.routes(kind).items():
            key=oid+suffix;codec=route['codec']
            if codec not in ('ManagedForm','Flowchart') or key not in streams:continue
            try:
                if any(metadata_references.resource_value_pairs(codec,s.inflate(streams[key]))):
                    result['predefined_resource_dependencies']=sorted(relations.keys()-{oid,s.ZERO})
            except (ValueError,TypeError,IndexError,UnicodeError):
                # The exporter still handles resource layouts outside the known native readers.
                continue
    if kind=='Configuration' and streams:
        try:
            owners={identity:dict(kind=kind,object_id=oid) for identity in native_streams.identities(metadata)}
            roles=native_streams.roles(kind,oid,streams,owners)
        except (ValueError,IndexError,UnicodeError):
            roles={}
        for name,role in roles.items():
            if role not in native_streams.STRUCTURED_ROLES:continue
            try:
                if role=='standalone-content' and root_standalone(body,metadata,platform)!=name:continue
                resource_refs.update(external_dependencies.stream_references(
                    kind,oid,body,{name:s.inflate(streams[name])},owners,partial=True))
            except (ValueError,IndexError,UnicodeError):
                # Keep the native result available. XML export checks every selected record.
                continue
    result['references']=sorted((set(result['references'])|resource_refs)-{oid,s.ZERO})
    result['dependencies']=sorted((relations.keys()|resource_refs)-{oid,s.ZERO})
    return result


def read_context(request):
    oid=str(uuid.UUID(request['object_id']))
    storage=s.decode_storage(request['snapshot'])
    (_,docs,compressed,streams),=external_data.iter_native(storage,{oid},partial_externals=True)
    metadata=docs[0]
    result=snapshot_context(oid,request['platform'],s.inflate(compressed),metadata,streams)
    context=request.get('context')
    if 'context_file' in request:
        if context is not None:raise ValueError('Multiple sources for addressed graph')
        context=metadata_context.read_context_file(request['context_file'],request.get('context_artifact'))
    if context is not None:
        result.update(addressed_context(context,oid,metadata,result,request.get('context_names') or ()))
    return result


def addressed_context(context, oid, metadata, plan, context_names):
    """Resolve names via one graph and select only the bodies required by ibcmd."""
    rows={};native_rows={};feature_references=plan.get('feature_references')
    for key,docs in metadata_context.iter_context_objects(context):
        row=docs[0]
        if key==oid:serialization_context.validate_metadata(metadata,row,oid)
        rows[key]=dict(id=key,class_id=s.val(row[2]),parent_id=s.val(row[3]),name=s.val(row[9]))
        if feature_references:native_rows[key]=row
    if oid not in rows:raise ValueError('Selected object is absent from addressed context')
    registered=set()
    for collection in plan['collections']:
        for child in collection['ids']:
            row=rows.get(child,{})
            if (row.get('class_id'),row.get('parent_id'))!=(collection['class_id'],oid):
                raise ValueError('Stored child differs from addressed context')
            registered.add(child)
    names=set(context_names)
    parents={rows[oid]['parent_id']}-{s.ZERO}
    if not parents<=rows.keys():raise ValueError('Selected parent is absent from addressed context')
    references=set(plan['references'])
    if feature_references:references.update(object_view_context.reference_owners(native_rows.items(),feature_references))
    candidates=(registered|set(plan['dependencies'])|references|parents)&rows.keys()
    pending=list((references|parents)&rows.keys())
    pending.extend(key for key in candidates if rows[key]['name'] in names)
    bodies=set()
    while pending:
        key=pending.pop()
        if key==oid or key in bodies:continue
        bodies.add(key)
        parent=rows[key]['parent_id']
        if parent==s.ZERO:continue
        if parent not in rows:raise ValueError('Dependency parent is absent from addressed context')
        pending.append(parent)
    return dict(descriptions=[rows[key] for key in sorted(candidates|bodies|{oid})],body_ids=sorted(bodies))


def dispatch(request):
    return read_context(request) if request.get('mode')=='context' else compare(request)
