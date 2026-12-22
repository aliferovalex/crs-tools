"""Rebuild one verified archived repository version as a local CF."""

import os
from pathlib import Path
import tempfile

from crs_tools.repository import external_data
from crs_tools.repository.file_exchange import storage_decoder
from crs_tools.formats import cf_records
from crs_tools.formats.native_storage_file import FileStorage, publish_new
from crs_tools.cache.repository_cache import _inventory, version_image
from crs_tools.changes.native_history import HistoryStateError, version_identities
from crs_tools.repository.repository_objects import GET_VERSION, _value
from crs_tools.runtime import resource_limits


def download(history, number, version_id, archive):
    """Check both the numeric revision and its UUID in the server receipt."""
    with storage_decoder(archive, expected_version=(number, version_id)) as (write, receipt):
        history.repository.session.receive(GET_VERSION, write, lambda p: _value(p, 'verNum', number),
                                           automatic_size=True)
    return receipt['root_id']


def decode(archive, root, platform):
    index = external_data.version_index(FileStorage(archive))
    metadata = ((oid, docs) for oid, docs, _, _ in
                external_data.iter_native(index, stream_filter=lambda *_: False))
    actual, records, objects = _inventory(metadata, compact=True)
    if actual != root:
        raise ValueError('Historical archive root differs from its receipt')
    image, packed_streams = version_image(index, root, records, objects, platform)
    return records, objects, image, packed_streams


def export(history, number, output_file, *, expected_version_id=None):
    target = Path(output_file)
    if target.suffix.lower() != '.cf' or os.path.lexists(target) or not target.parent.is_dir():
        raise ValueError('Historical CF output must be a new .cf file in an existing directory')
    target = target.parent.resolve() / target.name
    rows = history.versions(number, include_file=False)
    versions = version_identities(rows, first=number, last=number)
    if expected_version_id is not None and versions.get(number) != expected_version_id:
        raise HistoryStateError('The selected version no longer matches expected_version_id')
    if not versions:
        raise ValueError('Historical repository version was not found')
    row = rows[0]
    version_id = versions[number]
    with tempfile.TemporaryDirectory(prefix='crs-export-', dir=target.parent) as folder:
        working = Path(folder)
        archive = working / 'version.bin'
        root = download(history, number, version_id, archive)
        records, objects, image, packed_streams = decode(archive, root, row['platform'])
        candidate = working / 'archive.cf'
        cf_records.write_cf(candidate, image, file_backed=True, packed_members=packed_streams)
        result = dict(file=str(target), sha256=resource_limits.file_digest(candidate), bytes=candidate.stat().st_size,
                      version=number, repository_version=version_id, root_id=root, objects=len(objects))
        history.check_version_identities(versions, first=number, last=number)
        publish_new(candidate, target)
        return result
