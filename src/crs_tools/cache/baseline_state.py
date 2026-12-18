"""Active baseline pointers and inputs pinned by pending operations."""
import json
import os
from pathlib import Path
from typing import NamedTuple
import uuid

from crs_tools.cache import repository_cache
from crs_tools.repository.cf_versions import expected_versions, source_versions
from crs_tools.storage.frozen_inputs import require_snapshot_id


NATIVE_VERSION_EVIDENCE = 'native-cf'


def git_layout():
    return dict(workspace_layout='git', working_directory=None, working_directory_created=False)


def git_pointer(manifest):
    raw = json.dumps(manifest, ensure_ascii=False, separators=(',', ':'))
    return dict(baseline_id=manifest['baseline_id'], manifest=raw,
                manifest_sha256=repository_cache.digest(raw.encode()))


def activate(cache, pointer):
    temporary = cache.directory / ('baseline-' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(pointer), encoding='utf-8')
        os.replace(temporary, cache.directory / 'baseline.json')
    finally:
        temporary.unlink(missing_ok=True)


def checked_manifest(raw, pointer):
    key = pointer['baseline_id']
    if repository_cache.digest(raw) != pointer['manifest_sha256']:
        raise ValueError('Baseline manifest checksum mismatch')
    manifest = json.loads(raw)
    if manifest['schema'] != 1 or manifest['baseline_id'] != key:
        raise ValueError('Invalid baseline manifest')
    if pointer.get('workspace_layout') == 'git':
        manifest.update(git_layout())
    if 'git_xml' in pointer:
        manifest['git_xml'] = pointer['git_xml']
    return manifest


def manifest_for(cache, pointer):
    key = require_snapshot_id(pointer['baseline_id'], 'Invalid baseline identity')
    if 'manifest' in pointer:
        raw = pointer['manifest'].encode()
    else:
        raw = (cache.directory / 'baselines' / key / 'manifest.json').read_bytes()
    return checked_manifest(raw, pointer)


def header(directory):
    """Authenticate only pointer/manifest, for dispatch before payload checks."""
    cache = repository_cache.Cache(directory)
    path = cache.directory / 'baseline.json'
    if not path.is_file():
        raise ValueError('Initialize the XML baseline first')
    return manifest_for(cache, json.loads(path.read_text(encoding='utf-8')))


def verify_frozen_versions(request, directory, fingerprint, root_id, objects):
    """Accept version evidence only from the active baseline at its exact path."""
    settings = request.get('baseline_update')
    if not settings:
        raise ValueError('Source export needs ConfigDumpInfo.xml or an active native XML baseline')
    if settings.get('use_git'):
        raise ValueError('Git XML source needs ConfigDumpInfo.xml from the compiler')
    cache = repository_cache.Cache(settings['cache_directory'])
    manifest = header(cache.directory)
    expected_directory = cache.directory/'baselines'/manifest['baseline_id']/'xml'
    if (manifest.get('version_evidence') != NATIVE_VERSION_EVIDENCE
            or manifest.get('kind') == 'partial'
            or expected_directory != directory
            or manifest['xml_fingerprint'] != fingerprint
            or manifest['baseline_id'] != settings['baseline_id']
            or manifest['cache_generation'] != settings['generation']
            or manifest['root_id'] != root_id
            or any(manifest[key] != request.get(key) for key in ('repository_version','repository_id','platform'))):
        raise ValueError('Source export differs from the active native XML baseline')
    state, cf = cache.load_state()
    if (state['generation'] != manifest['cache_generation']
            or any(state[key] != manifest[key] for key in ('cf_sha256','root_id','repository_version','repository_id','platform'))
            or expected_versions(state) != source_versions(objects)):
        raise ValueError('Active native XML baseline versions differ from the current repository')
    base_cf = request.get('compiler', {}).get('base_cf')
    if base_cf is not None and Path(base_cf).resolve() != cf:
        raise ValueError('Compiler base differs from the active native XML baseline')
    return cf


class RetainedInputs(NamedTuple):
    baselines: set
    versions: set


def retained_inputs(root, current):
    """Existing receipts can still need their source during conflict recovery."""
    pending = root / 'pending'
    pins = RetainedInputs(set(), set())
    if not os.path.lexists(pending):
        return pins
    if pending.resolve(strict=True) != pending:
        raise ValueError('unsafe_pending_directory')
    for folder in pending.iterdir():
        path = folder / 'receipt.json'
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('unsafe_pending_receipt')
        row = json.loads(path.read_bytes())
        if (row['schema'] != 1 or require_snapshot_id(row['receipt_id']) != folder.name
                or any(row[k] != current[k] for k in ('repository_id', 'platform', 'root_id'))
                or not isinstance(row['source_version'], str) or not row['source_version']):
            raise ValueError('unexpected_pending_receipt')
        pins.baselines.add(require_snapshot_id(row['baseline_id']))
        pins.versions.add(row['source_version'])
    return pins


def object_versions(objects):
    return {oid:{key:row[key] for key in ('class_id','parent_id','local','externals')} for oid,row in objects.items()}
