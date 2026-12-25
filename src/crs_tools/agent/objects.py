"""Addressed changes.prepare without workspace initialization or a base CF."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from crs_tools.agent.history_entries import HistoricalRestoreError
from crs_tools.agent.reports import publish_packet, publish_review, sparse_files, text_diff
from crs_tools.exports import export_snapshot
from crs_tools.metadata import native_streams
from crs_tools.build import object_commit
from crs_tools.exports import partial_baseline
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata
from crs_tools.repository import repository_metadata
from crs_tools.changes import metadata_type_references
from crs_tools.changes import metadata_references
from crs_tools.formats import xml_namespaces
from crs_tools.changes import xml_compare
from crs_tools.changes import bootstrap_context
from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN,root_resource_inputs
from crs_tools.changes.root_registration_edits import PLAN_FILE as ROOT_COLLECTION_PLAN


def restore_stream_proofs(source, field):
    proofs = {}
    for row in source.get('objects', [source]):
        for key, proof in row.get(field, {}).items():
            if key in proofs:
                raise HistoricalRestoreError('Historical restore found ambiguous resource ownership: '+key)
            proofs[key] = proof
    return proofs


def verify_restore(result, directory, source, selected):
    changed = set(result.get('changed_ids', ()))
    created = set(result.get('new_ids', ()))
    registrations = source.get('registration_owners', ())
    names = source.get('name_changes', ())
    subtree = source.get('subtree', {})
    recreated = selected if registrations else set(subtree.get('recreated_ids', ()))
    removed_objects = subtree.get('removed_objects', {})
    previous_paths = set()
    if registrations:
        valid = result['has_changes'] and changed == {row['object_id'] for row in registrations}
    elif names:
        registrations = source['rename_registrations']
        previous_paths = set(source['previous_files'])
        owners = {row['object_id'] for row in registrations}
        retained = set(result['review'].get('retained_descendants', ()))
        targets = {row['id']: row['name'] for row in result.get('descriptions', ())}
        valid = (result['has_changes']
                 and retained <= set(source['retained_candidates'])
                 and changed <= selected | owners | retained
                 and all(targets.get(row['object_id']) == row['after'] for row in names))
    else:
        valid = not result['has_changes'] or bool(changed or created or removed_objects) and changed <= selected
    if not valid or created != recreated or set(result.get('removed_ids', ())) != removed_objects.keys():
        raise HistoricalRestoreError('Historical restore requires changing objects outside the selection')
    if subtree:
        proof = {row['id']:row for row in result.get('verification', ())}
        for oid, groups in subtree['child_collections'].items():
            owner = proof.get(oid, {})
            if owner.get('native_children', owner.get('children')) != groups['after']:
                raise HistoricalRestoreError('Prepared object differs from the historical native child collections: '+oid)
    entries = source.get('objects', [source])
    expected = {name: digest for row in entries for name, digest in row['files'].items()}
    expected.update((row['file'], row['after_sha256']) for row in registrations)
    inventory = [row['file_inventory'] for row in entries if 'file_inventory' in row]
    added = {path for row in inventory for path in row['added']}
    removed = {path for row in inventory for path in row['removed']}
    target = result['target_files']
    changed_files = set(result['review'].get('changed_files', ()))
    deleted_files = set(result['review'].get('deleted_files', ()))
    if inventory:
        original = result['source_files'].keys()
        unapplied = (added-changed_files) | (added & original) | (removed-deleted_files)
        unapplied |= (removed-original) | (removed & target.keys())
        if unapplied:
            raise HistoricalRestoreError('Prepared object did not apply verified historical file changes: '
                                         + ', '.join(sorted(unapplied)))
    resource_removals = restore_stream_proofs(source, 'resource_removals')
    if resource_removals:
        streams = {row['id']: {stream['name'] for stream in row['streams']}
                   for row in result.get('verification', ())}
        if (resource_removals != result['review'].get('historical_resource_removals') or any(
                proof['owner_id'] not in selected or proof['owner_id'] not in streams
                or key in streams[proof['owner_id']] or not set(proof['files']) <= removed
                for key, proof in resource_removals.items())):
            raise HistoricalRestoreError('Prepared packet did not remove the verified historical resource stream')
    retained = restore_stream_proofs(source, 'retained_streams')
    if retained:
        verification = {row['id']: row for row in result.get('verification', ())}
        for key, proof in retained.items():
            owner = proof['owner_id']
            if owner not in selected:
                raise HistoricalRestoreError('Historical stream retention is outside the selection: '+key)
            if owner not in changed:
                continue
            bound = verification.get(owner, {})
            version = (UUID(proof['version']).bytes_le+bytes(4)).hex()
            if (bound.get('body_sha256') != proof['owner_body_sha256']
                    or dict(name=key,version=version) not in bound.get('streams', ())):
                raise HistoricalRestoreError('Prepared packet did not retain the verified historical resource stream: '+key)
    deleted_paths = deleted_files - (previous_paths | removed)
    if removed_objects:
        declarations = {row['path'] for row in removed_objects.values()}
        prefixes = tuple(path.removesuffix('.xml')+'/' for path in declarations)
        deleted_paths = {path for path in deleted_paths
                         if path not in result['source_files'] or (path not in declarations and not path.startswith(prefixes))}
    if deleted_paths or changed_files - expected.keys():
        raise HistoricalRestoreError('Prepared object differs from the verified historical files')
    for name, digest in expected.items():
        raw = (directory/name).read_bytes()
        if (sha256(raw).hexdigest() != digest or name not in target
                or not xml_compare.file_equal(name, raw, target[name])):
            raise HistoricalRestoreError('Prepared object differs from the verified historical file: '+name)


def prepare(params,config,reader,checker,*,restored_from=None,restore_ids=()):
    output=Path(params['output_directory'])
    if not output.is_dir() or any(output.iterdir()):raise ValueError('Addressed output must be a new empty directory')
    with TemporaryDirectory(prefix='crs-packet-',dir=output) as stage:
        return _prepare(params,config,reader,checker,Path(stage)/'packet.bin',
                        restored_from=restored_from,restore_ids=restore_ids)


def _prepare(params,config,reader,checker,packet_output,*,restored_from=None,restore_ids=()):
    directory=Path(params['directory']);snapshot=partial_baseline.scan(directory)
    documents={};metadata_count=0
    for name in snapshot:
        if not xml_compare.xml_source_file(name):continue
        text=(directory/name).read_text(encoding='utf-8-sig')
        xml_compare.document(text)
        root,scopes=xml_namespaces.parse(text)
        if root.tag=='{'+xml_namespaces.MD+'}MetaDataObject':
            metadata_count+=1
        documents[name]=(text,root,scopes)
    removed_modules=config.get('workspace_modules')
    compiled_inputs=params.keys()&{'form_cf','resource_cf'}
    form_files=native_streams.managed_form_files(snapshot,allow_module_only=not compiled_inputs)
    template_files=native_streams.template_files(snapshot)
    xdto_files=native_streams.xdto_schema_files(snapshot)
    donor_input=compiled_inputs=={'form_cf'} and form_files and not restored_from
    source_probe=None
    scoped_form_files=False
    scoped_resource=None
    if not (compiled_inputs or restored_from or removed_modules) and (form_files or template_files or xdto_files):
        oid=params['object_id']
        source_probe=reader(dict(snapshot_ids=[oid],streams=[],include_context=False))
        packed=native_metadata.decode_storage(source_probe['snapshots'][oid])
        header,_=native_metadata.read_record(packed,12)
        metadata=repository_metadata.documents(header,oid)[0]
        kind=metadata_identifiers.class_labels().get(native_metadata.val(metadata[2]),'')
        revision_six=repository_metadata.revision(metadata)=='6'
        scoped_form_files=form_files and kind.endswith('Form') and revision_six
        if revision_six and (template_files and kind.endswith('Template') or xdto_files and kind=='XDTOPackage'):
            from crs_tools.repository import external_data
            from crs_tools.exports import object_xml_changes

            (_,_,body,_),=external_data.iter_native(packed,{oid},partial_externals=True)
            scoped_resource=object_xml_changes.adopted_resource_codec(kind,oid,native_metadata.inflate(body))
    lifecycle=bool(removed_modules) or not (donor_input or scoped_resource) and (bool(metadata_count or compiled_inputs) or ROOT_RESOURCE_PLAN in snapshot or ROOT_COLLECTION_PLAN in snapshot or bool(root_resource_inputs(snapshot))
               or (not scoped_form_files and (native_streams.standalone_module_group(snapshot)
                   or any(native_streams.standalone_input(name) for name in snapshot))))
    names=set()
    # Whole declarations and explicit root plans use lifecycle ownership checks
    # and selected resources. Scoped all-asset export is unnecessary even
    # for one form or one ordinary object with BSL/Help/templates.
    for text,root,scopes in (() if lifecycle else documents.values()):
        for node in root.iter():
            if node.tag in ('{http://v8.1c.ru/8.1/data/core}Type','{http://v8.1c.ru/8.1/data/core}TypeSet'):
                value=metadata_type_references.declared_type(node,scopes)
                if value and '.' in value:names.add(value.split('.',1)[1])
        for value in metadata_references.required(text):
            _,name,_,_=metadata_references.reference_name(value)
            if name:names.add(name)
    # The scoped reader accepts at most 255 names. Large whole files use the
    # coherent graph and lazy addressed source reads instead of inheriting
    # that transport selection limit as a compiler/preparation restriction.
    compact_additions = None
    if ROOT_COLLECTION_PLAN in snapshot and not (compiled_inputs or restored_from or removed_modules):
        from crs_tools.changes import root_append

        compact_additions = root_append.candidate(directory/ROOT_COLLECTION_PLAN, documents, snapshot)
    scoped_donor=False
    if compact_additions is not None:
        from crs_tools.repository.repository_objects import public_description

        root=params['object_id']
        scoped=reader(dict(snapshot_ids=[root],streams=[],include_context=False,include_inventory=True))
        if scoped['repository_version_after']!=scoped['repository_version']:
            raise ValueError('Repository changed before compact root preparation')
        if scoped['platform']!=config['platform']:raise ValueError('Compact root context belongs to another platform')
        if (set(scoped['snapshots'])!={root} or set(scoped['descriptions'])!={root}
                or scoped['inventory'].get(root)!=scoped['descriptions'][root]):
            raise ValueError('Inconsistent compact root source')
        current=dict(scoped,description=public_description(scoped['descriptions'][root]),
                     snapshots=[scoped['snapshots'][root]],descriptions={},context_unavailable=False)
    elif lifecycle or len(names)>255:
        graph=reader(dict(snapshot_ids=[],streams=[]));checked=checker(params['object_id'])
        if (graph['repository_id'],graph['repository_version'],graph['repository_version_after'])!=(checked['repository_id'],checked['repository_version'],checked['repository_version']):
            raise ValueError('Repository changed before addressed lifecycle preparation')
        if graph['platform']!=config['platform']:raise ValueError('Addressed lifecycle context belongs to another platform')
        current=dict(checked,repository=graph['repository'],context=graph['context'],snapshots=[],descriptions={},context_unavailable=False)
    else:
        selection=dict(object_id=params['object_id'],format='xml',scoped=True,context_names=sorted(names))
        if donor_input:selection['managed_form_stream_only']=True
        if scoped_resource=='Template':
            from crs_tools.changes import xml_metadata_references

            primary=next((path for path in snapshot if path.endswith('/Ext/Template.xml')),None)
            if primary is not None:
                selection['template_providers']=xml_metadata_references.template_providers(
                    (directory/primary).read_text(encoding='utf-8-sig'))
        current=reader(selection)
        scoped_donor=bool(donor_input and current['snapshots'])
    if source_probe is not None:
        if (source_probe['repository_version']!=source_probe['repository_version_after']
                or (current['repository_id'],current['repository_version'],current['repository'],config['platform'])!=(
                    source_probe['repository_id'],source_probe['repository_version'],source_probe['repository'],source_probe['platform'])):
            raise ValueError('Repository changed after checking the addressed metadata revision')
    if config.get('repository') is not None and config['repository']!=current['repository']:raise ValueError('Addressed repository alias differs from profile')
    options=dict(object_id=params['object_id'],expected_version=params['expected_version'],sources=current,
        directory=str(directory),platform=config['platform'],executable=config['ibcmd'],
        compiler_timeout_seconds=config.get('compiler_timeout_seconds'),packet_output=packet_output)
    options.update((field,params[field]) for field in compiled_inputs)
    if lifecycle and config.get('identity_cache') is not None:
        options['_identity_cache']=config['identity_cache']
    if removed_modules:options['_reviewed_module_sources']=removed_modules
    if scoped_donor:options['_scoped_form_donor']=True
    if restored_from is not None:
        options['_historical_resource_removals']=restore_stream_proofs(restored_from,'resource_removals')
        entries = restored_from.get('objects')
        if entries is None:
            # A single-object receipt carries the UUID in the request only.
            entries = [dict(restored_from, object_id=params['object_id'])]
        options['_historical_removed_files'] = {
            (row['object_id'], path)
            for row in entries
            for path in row.get('file_inventory', {}).get('removed', ())
        }

    def fetcher(ids,streams):
        if 'inventory' in current:
            raise bootstrap_context.ContextRequired('Compact root preparation requires additional source metadata')
        return reader(dict(snapshot_ids=ids,streams=streams,include_context=False,
                           expected_repository_version=current['repository_version']))
    try:
        if compact_additions and not compact_additions.isdisjoint(current['inventory']):
            raise bootstrap_context.ContextRequired('A proposed branch contains an existing repository UUID')
        result=object_commit.prepare(options,fetcher=fetcher)
    except bootstrap_context.ContextRequired:
        if current.get('context') is not None:raise
        graph=reader(dict(snapshot_ids=[],streams=[]))
        if (graph['repository_id'],graph['repository_version'],graph['repository_version_after'])!=(current['repository_id'],current['repository_version'],current['repository_version']):
            raise ValueError('Repository changed before addressed bootstrap context read')
        if graph['platform']!=config['platform'] or graph['repository']!=current['repository']:
            raise ValueError('Addressed bootstrap context belongs to another repository/platform')
        current=dict(current,context=graph['context'])
        if current.pop('inventory',None) is not None:
            current['snapshots']=[]
        options['sources']=current
        options.pop('_scoped_form_donor',None)
        result=object_commit.prepare(options,fetcher=fetcher)
    check=checker(params['object_id'])
    if ((check['repository_version'],check['repository_id'])!=(current['repository_version'],current['repository_id'])
            or any(check['description'].get(key)!=value for key,value in current['description'].items())):
        raise ValueError('Repository or addressed source changed during preparation')
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed source files changed during preparation')
    output=Path(params['output_directory'])
    review=dict(addressed=True,has_changes=result['has_changes'],captured=False,committed=False,baseline_required=False,
        baseline_updated=False,packet_file=None,plan=result['review'])
    if restored_from is not None:
        verify_restore(result,directory,restored_from,set(restore_ids) or {params['object_id']})
        review['restored_from']=restored_from
    export_snapshot.write_files(output/'original',result['source_files'],exclusive=True)
    export_snapshot.write_files(output/'submitted',result['target_files'],exclusive=True)
    diff=text_diff(output,result['review']['diff'])
    review['plan']=dict(result['review'],diff=diff['diff'],diff_truncated=diff['diff_truncated'])
    review.update(diff)
    if result['has_changes']:
        path=publish_packet(output,result,current['repository_id'],result['source_descriptions'],config)
        originals=result['source_files'].keys()|result['review'].get('unavailable_source_xml',{}).keys()
        review.update(packet_file=path,files=sparse_files(result['review'],originals))
    publish_review(output,review)
    return review
