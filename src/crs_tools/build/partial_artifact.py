"""Verify the reviewed partial CF and hold its cache generation during binding."""

from contextlib import contextmanager
from pathlib import Path
import uuid

from crs_tools.cache import repository_cache
from crs_tools.changes import commit_artifacts
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage import workspace_index
from crs_tools.workspace import baseline_reader


def reviewed_resources(review):
    supplied=review.get('supplied_resource_records',[])
    indexes=review.get('compiled_information_index_records',[])
    if not isinstance(supplied,list) or any(not isinstance(key,str) for key in supplied):
        raise ValueError('Invalid supplied resource record list')
    if not isinstance(indexes,list) or any(not isinstance(key,str) for key in indexes):
        raise ValueError('Invalid compiled additional index list')
    return supplied,indexes


def read_review(request):
    """Check the exact bytes before selecting the preparation route."""
    directory=Path(request['compilation_directory']).resolve()
    review,actual=commit_artifacts.read_document(directory/'review.json')
    if actual!=commit_artifacts.checksum(request['review_sha256']):
        raise ValueError('Partial compilation review changed')
    return review


@contextmanager
def verified_artifact(request,review,kind):
    """Hold the cache fence while authenticating a reviewed CF and its basis."""
    directory=Path(request['compilation_directory']).resolve()
    if (review.get('schema')!=1 or review.get('kind')!=kind
            or review.get('compilation_only') is not True or review.get('has_changes') is not True):
        raise ValueError('Expected a changed local partial compilation artifact')
    for name,key in [('compiled.cf','compiled_cf_sha256'),('changes.diff','diff_sha256')]:
        path=directory/name
        if path.is_symlink() or directory not in path.resolve().parents or limits.file_digest(path)!=review[key]:
            raise ValueError('Partial compilation artifact changed: '+name)
    if str(uuid.UUID(request['repository_id']))!=review['repository_id'] or request['platform']!=review['platform']:
        raise ValueError('Partial compilation belongs to another repository/platform')
    version=str(uuid.UUID(request['repository_version']))
    if str(uuid.UUID(request['repository_version_after']))!=version:
        raise ValueError('Repository changed while obtaining partial preparation sources')
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        direct=kind=='partial-compilation'
        basis,data=baseline_reader.read_with_coverage(cache.directory,keyed=('entries',) if direct else ())
        if (basis['baseline_id']!=review['baseline_id'] or basis.get('kind')!='partial'
                or basis['cf_sha256']!=review['source_cf_sha256'] or basis['cache_generation']!=review['cache_generation']):
            raise ValueError('Partial compilation baseline changed')
        source=cache.directory/'generations'/review['cache_generation']/'base.cf'
        state_path = source.parent/workspace_index.NATIVE
        reference, fingerprint = commit_artifacts.read_document(state_path)
        if fingerprint!=review['source_state_sha256']:
            raise ValueError('Partial compilation source state was modified')
        sections=('objects','entries','packed_entries') if direct else ()
        state=workspace_index.resolve_reference(state_path,reference,keyed=sections)
        if (state['repository_id'],state['platform'],state['root_id'],state['cf_sha256'])!=(review['repository_id'],review['platform'],basis['root_id'],basis['cf_sha256']):
            raise ValueError('Partial compilation source state changed')
        objects_root,rows,objects=repository_cache.inventory(request['context'])
        if objects_root!=basis['root_id']:raise ValueError('Current context belongs to another configuration root')
        yield review,basis,data,state,source,rows,objects,directory,version
