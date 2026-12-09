"""Addressed changes.prepare without workspace initialization or a base CF."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from agent_preparation import HistoricalRestoreError,publish_packet
from agent_reports import publish_review,text_diff
import export_snapshot,native_streams,object_commit,partial_baseline
import metadata_identifiers,native_metadata,repository_metadata
import metadata_type_references,metadata_references,xml_namespaces,xml_compare
import object_bootstrap
from partial_resource_files import ROOT_RESOURCE_PLAN,root_resource_inputs
from root_registration_edits import PLAN_FILE as ROOT_COLLECTION_PLAN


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
    documents=[];metadata_count=0
    for name in snapshot:
        if not xml_compare.xml_source_file(name):continue
        text=(directory/name).read_text(encoding='utf-8-sig')
        xml_compare.document(text)
        root,scopes=xml_namespaces.parse(text)
        if root.tag=='{'+xml_namespaces.MD+'}MetaDataObject':
            metadata_count+=1
        documents.append((text,root,scopes))
    compiled_inputs=params.keys()&{'form_cf','resource_cf'}
    form_files=native_streams.managed_form_files(snapshot,allow_module_only=not compiled_inputs)
    donor_input=compiled_inputs=={'form_cf'} and form_files and not restored_from
    form_probe=None
    scoped_form_files=False
    if not (compiled_inputs or restored_from) and form_files:
        oid=params['object_id']
        form_probe=reader(dict(snapshot_ids=[oid],streams=[],include_context=False))
        packed=native_metadata.decode_storage(form_probe['snapshots'][oid])
        header,_=native_metadata.read_record(packed,12)
        metadata=repository_metadata.documents(header,oid)[0]
        kind=metadata_identifiers.class_labels().get(native_metadata.val(metadata[2]),'')
        scoped_form_files=kind.endswith('Form') and repository_metadata.revision(metadata)=='6'
    lifecycle=not donor_input and (bool(metadata_count or compiled_inputs) or ROOT_RESOURCE_PLAN in snapshot or ROOT_COLLECTION_PLAN in snapshot or bool(root_resource_inputs(snapshot))
               or (not scoped_form_files and (native_streams.standalone_module_group(snapshot)
                   or any(native_streams.standalone_input(name) for name in snapshot))))
    names=set()
    # Whole declarations and explicit root plans use lifecycle ownership checks
    # and selected resources. Scoped all-asset export is unnecessary even
    # for one form or one ordinary object with BSL/Help/templates.
    for text,root,scopes in (() if lifecycle else documents):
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
    append = None
    if ROOT_COLLECTION_PLAN in snapshot and not (compiled_inputs or restored_from):
        import root_append

        append = root_append.candidate(directory/ROOT_COLLECTION_PLAN, documents, snapshot)
    scoped_donor=False
    if append:
        checked=checker(params['object_id'])
        scoped=reader(dict(snapshot_ids=[params['object_id']],streams=[],include_context=False,
                           include_inventory=True,expected_repository_version=checked['repository_version']))
        if (scoped['repository_id'],scoped['repository_version'],scoped['repository_version_after'])!=(
                checked['repository_id'],checked['repository_version'],checked['repository_version']):
            raise ValueError('Repository changed before compact root preparation')
        if scoped['platform']!=config['platform']:raise ValueError('Compact root context belongs to another platform')
        current=dict(checked,repository=scoped['repository'],inventory=scoped['inventory'],
                     snapshots=list(scoped['snapshots'].values()),descriptions={},context_unavailable=False)
    elif lifecycle or len(names)>255:
        graph=reader(dict(snapshot_ids=[],streams=[]));checked=checker(params['object_id'])
        if (graph['repository_id'],graph['repository_version'],graph['repository_version_after'])!=(checked['repository_id'],checked['repository_version'],checked['repository_version']):
            raise ValueError('Repository changed before addressed lifecycle preparation')
        if graph['platform']!=config['platform']:raise ValueError('Addressed lifecycle context belongs to another platform')
        current=dict(checked,repository=graph['repository'],context=graph['context'],snapshots=[],descriptions={},context_unavailable=False)
    else:
        selection=dict(object_id=params['object_id'],format='xml',scoped=True,context_names=sorted(names))
        if donor_input:selection['managed_form_stream_only']=True
        current=reader(selection)
        scoped_donor=bool(donor_input and current['snapshots'])
    if form_probe is not None:
        if (form_probe['repository_version']!=form_probe['repository_version_after']
                or (current['repository_id'],current['repository_version'],current['repository'],config['platform'])!=(
                    form_probe['repository_id'],form_probe['repository_version'],form_probe['repository'],form_probe['platform'])):
            raise ValueError('Repository changed after checking the form metadata revision')
    if config.get('repository') is not None and config['repository']!=current['repository']:raise ValueError('Addressed repository alias differs from profile')
    options=dict(object_id=params['object_id'],expected_version=params['expected_version'],sources=current,
        directory=str(directory),platform=config['platform'],executable=config['ibcmd'],
        compiler_timeout_seconds=config.get('compiler_timeout_seconds'),packet_output=packet_output)
    options.update((field,params[field]) for field in compiled_inputs)
    if scoped_donor:options['_scoped_form_donor']=True
    if restored_from is not None:
        options['_historical_resource_removals']=restore_stream_proofs(restored_from,'resource_removals')

    def fetcher(ids,streams):
        if 'inventory' in current:
            raise object_bootstrap.ContextRequired('Compact root preparation requires additional source metadata')
        return reader(dict(snapshot_ids=ids,streams=streams,include_context=False,
                           expected_repository_version=current['repository_version']))
    try:result=object_commit.prepare(options,fetcher=fetcher)
    except object_bootstrap.ContextRequired:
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
        files=[dict(path=name,action='modify' if name in originals else 'create') for name in result['review']['changed_files']]
        files.extend(dict(path=name,action='delete') for name in result['review'].get('deleted_files',[]))
        review.update(packet_file=path,files=files)
    publish_review(output,review)
    return review
