"""Freeze exactly the reviewed whole files for ordinary and structural receipts."""

from pathlib import Path
import uuid

from crs_tools.build import partial_records
from crs_tools.cache import repository_cache
from crs_tools.cache.baseline_state import object_versions
from crs_tools.changes import partial_refresh, partial_resource_files
from crs_tools.changes.packet_builder import payload_digest
from crs_tools.exports import partial_baseline as partial
from crs_tools.runtime import resource_limits as limits
from crs_tools.workspace.baseline_reader import editable_directory


KIND='partial-baseline-update'


def submitted(directory,review):
    rows=review.get('submitted_files')
    root_plan=partial_resource_files.root_control_paths(review) or partial_resource_files.root_control_paths(review.get('structure',{}))
    if not isinstance(rows,dict) or not (rows or root_plan):raise ValueError('Reprepare partial packet with a submitted XML snapshot')
    expected={name:{k:row[k] for k in ('bytes','sha256')} for name,row in rows.items()}
    if partial.scan(directory)!=expected:raise ValueError('Submitted partial XML snapshot was modified')
    return rows


def store(request,dto,payload,review,rows,state,basis,cache,expected,objects,*,structure=None):
    """Publish one immutable receipt while the caller holds the cache lock."""
    directory=Path(request['compilation_directory']).resolve()
    working=editable_directory(basis);old_marker=(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
    promoted_rows=review['submitted_files']
    if structure:
        control=partial_resource_files.root_control_paths(structure)
        promoted_rows={name:row for name,row in promoted_rows.items() if name not in control}
    if rows!=promoted_rows:raise ValueError('Partial receipt file scope changed')
    if (working/partial.MARKER).is_symlink() or (working/partial.MARKER).read_bytes()!=old_marker:
        raise ValueError('Partial working marker changed')
    originals=partial_records.unprojected_files(directory,review)
    if not originals.keys()<=rows.keys():raise ValueError('Partial projected file escapes receipt scope')
    key=uuid.uuid4().hex;folder=cache.directory/'pending'/key;folder.mkdir(parents=True)
    (folder/'submitted').mkdir()
    partial.copy_files(directory/'submitted',folder/'submitted',rows)
    submitted(folder/'submitted',dict(review,submitted_files=rows))
    if originals:
        from crs_tools.exports.export_snapshot import write_files

        write_files(folder/'unprojected',originals,exclusive=True)
    receipt=dict(schema=1,kind=KIND,receipt_id=key,baseline_id=basis['baseline_id'],repository_id=state['repository_id'],
        root_id=state['root_id'],platform=state['platform'],source_version=dto['repository_version'],
        working_directory=str(working),old_marker_sha256=repository_cache.digest(old_marker),
        packet_sha256=payload_digest(payload),submitted_files=rows,expected_entries=expected,
        expected_objects=object_versions(objects),source_objects=object_versions(state['objects']),
        workspace_policy=partial_refresh.POLICY)
    if review.get('inline_changes') or structure or originals:receipt['refresh_representations']=True
    if originals:receipt['projected_reference_files']=review['projected_reference_files']
    if structure:receipt['structure']=structure
    partial.json_file(folder/'receipt.json',receipt)
    # Recheck immutable inputs after copying; publication never reads later
    # working edits to reconstruct what was sent.
    submitted(directory/'submitted',review)
    if limits.file_digest(directory/'review.json')!=request['review_sha256']:raise ValueError('Partial review changed during receipt registration')
    result=dict(kind=KIND,cache_directory=str(cache.directory),receipt_id=key,
        receipt_sha256=limits.file_digest(folder/'receipt.json'),executable=request['executable'],python=request['python'],
        workspace_policy=partial_refresh.POLICY)
    if receipt.get('refresh_representations'):result['refresh_representations']=True
    return result
