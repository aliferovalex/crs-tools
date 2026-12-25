"""Verify and stage extension XML from the platform or checked native records."""
from functools import lru_cache
from hashlib import sha1, sha256
from typing import NamedTuple
from xml.etree import ElementTree as ET

from crs_tools.changes import extension_image, xml_compare
from crs_tools.exports import export_coverage, export_snapshot
from crs_tools.exports.configuration_inventory import index_files
from crs_tools.formats import native_metadata
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import native_asset_owners, native_streams
from crs_tools.repository.external_data import VersionIndex
from crs_tools.workspace import environment_snapshot as snapshot, extension_declarations as declarations, git_baseline
from crs_tools.workspace.complete_delta import DUMP, declaration, designer_inventory
from crs_tools.workspace.extension_module_delta import frozen_tree


class HistoricalBasis(NamedTuple):
    basis: tuple
    previous: VersionIndex


class PendingForms(NamedTuple):
    """Verified direct edits, held back until Designer proves the remaining forms."""
    basis: tuple
    changes: dict
    intermediate: bytes
    expected: bytes
    forms: frozenset


def baseline(row, config, binding):
    old = row.get('prior')
    if not old or old['coverage'] != 'complete' or not config.get('git_directory'):
        return None
    if (old['kind'] != 'cfe' or any(old[k] != row[k] for k in ('kind', 'path', 'profile', 'repository_id'))
            or old['platform'] != config['platform'] or old['endpoint'] != snapshot.snapshot_endpoint(config['url'])
            or old['number'] >= row['number'] or old['repository_version'] == row['repository_version']
            or any(binding[k] != old[k] for k in ('repository_id', 'root_id', 'platform'))
            or binding['repository_version'] != row['repository_version']):
        raise ValueError('Extension XML baseline differs from preview')
    tree, files = frozen_tree(config, old)
    return (tree, files) if DUMP in files else None


def _prior_stream(index, key, token):
    oid = key.partition('.')[0]
    _, _, body, streams = index.entries[oid][1]
    stored = body if key == oid else streams[key]
    packed = index.payloads[stored]
    if stored != token or sha1(packed).hexdigest() != token:
        raise ValueError('Previous stream differs from frozen XML: '+key)
    return native_metadata.inflate(packed)


def verify(previous, output, root, tokens, native, files, read, prior_stream=None, *,
           normalized=(), registrations=()):
    fmt, original, versions = designer_inventory(previous)
    target_fmt, names, current = designer_inventory(output[DUMP])
    export_snapshot.check_versions(current, tokens,
                                   error='Extension inventory differs from configinfo')
    if (not fmt or fmt != target_fmt or any(names.get(k) != name for k,name in original.items())
            or len(set(names.values())) != len(names)):
        raise ValueError('Platform format, membership or metadata paths changed')
    changed = {k for k in current if current[k] != versions.get(k) and k not in normalized}
    if not changed:
        raise ValueError('Expected an incremental extension export')
    owners = {key.partition('.')[0] for key in changed}
    added = owners - versions.keys()
    allowed = {DUMP}
    removed = set()
    records = {}
    for oid in owners:
        path, kind, _ = declaration(names[oid])
        if (path in files) == (oid in added) or (oid in changed and path not in output):
            raise ValueError('Missing or colliding extension declaration: '+path)
        if oid in added and (root not in changed or not (
                (kind in ('CommonModule', 'Document', 'Form') and oid+'.0' in changed)
                or kind == 'Enum' or (kind == 'DataProcessor' and oid in registrations))):
            raise ValueError('Unsupported extension registration: '+oid)
        data = output[path] if oid in changed else read(path)
        records[oid] = declarations.definition(names[oid], oid, data)
        if oid in changed:
            if oid not in added and data == read(path):
                if (prior_stream is None or kind not in ('CommonModule','InformationRegister','Document','Subsystem')
                        or not declarations.equivalent(prior_stream(oid, versions[oid]), native[oid], oid)):
                    raise ValueError('Unproven native declaration change: '+oid)
            allowed.add(path)
    for oid in added:
        parent = root
        if oid not in registrations and records[oid]['kind'] != 'CommonModule':
            parent = declarations.adopted_parent(oid, records, root, added, names, native)
        links = records[parent]['node'].findall(MD+'ChildObjects/'+MD+records[oid]['kind'])
        if sum(item.text == records[oid]['name'] for item in links) != 1:
            raise ValueError('Missing extension registration: '+oid)
    for key in changed - owners:
        oid, _, suffix = key.partition('.')
        record = records[oid]
        route = native_streams.routes(record['kind']).get('.'+suffix)
        if not route or names[key] != names[oid]+'.'+route['role']:
            raise ValueError('Unexpected extension stream owner: '+key)
        path = native_streams.export_path(record, route)
        asset = dict(path=path, codec=route['codec'])
        before = {p for p in files if native_asset_owners.matches(asset,p)}
        after = {p: output[p] for p in output if native_asset_owners.matches(asset,p)}
        if not allowed.isdisjoint(after) or not removed.isdisjoint(before):
            raise ValueError('Ambiguous extension stream: '+key)
        raw = native[key]
        if route['codec'] == 'Module':
            text = export_coverage._module(raw)
            if (text is None or after.keys() != {path} or before != (set() if oid in added else {path})
                    or not xml_compare.file_equal(path, text.encode(), after[path])):
                raise ValueError('Unverified extension module: '+key)
        else:
            if oid in added and record['kind'] == 'Form' and route['codec'] == 'ManagedForm':
                if before or key in versions:
                    raise ValueError('Existing files for new form: '+key)
                layout = after.get(path, b'')
                if b'<!DOCTYPE' in layout.upper() or ET.fromstring(layout).tag != xml_compare.FORM+'Form':
                    raise ValueError('Invalid new extension form: '+key)
            elif prior_stream is None or key not in versions:
                raise ValueError('Unknown prior compound stream: '+key)
            else:
                export_coverage.verify_compound_outputs(record, route, prior_stream(key, versions[key]),
                                                        {p:read(p) for p in before})
            export_coverage.verify_compound_outputs(record, route, raw, after)
        if before == after.keys() and all(read(p) == data for p,data in after.items()):
            raise ValueError('Unproven native stream change: '+key)
        allowed.update(after)
        removed.update(before - after.keys())
    for path in output.keys() - allowed:
        if path not in files or read(path) != output[path]:
            raise ValueError('Unexpected incremental extension output: '+path)
    return {p:output[p] for p in allowed if p not in files or output[p] != read(p)}, removed


def project(basis, source, image, folder, export, *, tool='designer'):
    historical = basis if isinstance(basis, HistoricalBasis) else None
    if historical:
        basis = historical.basis
    pending = basis if isinstance(basis, PendingForms) else None
    if pending:
        basis = pending.basis
    tree, files = basis
    previous = pending.intermediate if pending else tree.blob(DUMP)
    folder.mkdir()
    (folder/DUMP).write_bytes(previous)
    export(folder)
    output = index_files(folder)
    if pending and output.get(DUMP) != pending.expected:
        raise ValueError('Platform inventory differs from the planned extension projection')
    if len(output) >= len(files):
        raise ValueError('Platform returned a complete export')
    archive = source.parent/'prior-version.bin'

    @lru_cache(maxsize=1)
    def previous_index():
        if historical:
            return historical.previous
        if not archive.is_file():
            raise ValueError('No previous native extension archive')
        return VersionIndex(FileStorage(archive))

    prior = {DUMP:previous}
    tree.read_files({p:files[p] for p in output if p in files and p != DUMP}, prior.__setitem__)

    def read(path):
        if path not in prior:
            prior[path] = tree.blob(path)
        return prior[path]

    with extension_image.open_records(source, image) as native:
        tokens = {k:v.hex() for k,v in image.manifest.entries.items()}
        changes, removed = verify(previous, output, image.manifest.root_id, tokens, native, files, read,
                                  lambda k,v: _prior_stream(previous_index(), k, v))
    if not pending:
        return stage(basis, changes, removed, len(output), 'xml_delta')
    if pending.changes.keys() & (output.keys() | removed):
        raise ValueError('Platform output overlaps the direct projection')
    changes.update(pending.changes)
    target, expected, proof = stage(basis, changes, removed, len(output)+len(pending.changes), 'sqlite_xml_forms')
    proof['direct_files'] = len(pending.changes)
    proof[tool+'_forms'] = len(pending.forms)
    return target, expected, proof


def stage(basis, changes, removed, exported, mode):
    tree, files = basis
    expected = {p:v for p,v in files.items() if p not in removed}
    expected.update({p:dict(bytes=len(raw), sha256=sha256(raw).hexdigest()) for p,raw in changes.items()})
    oid = tree.git.tree(changes, base=tree.tree, removed=removed)
    target = git_baseline.Tree(tree.git, oid)
    if snapshot.index_hash(target.inventory()) != snapshot.index_hash(expected):
        raise ValueError('Staged extension XML differs from the verified delta')
    return target, expected, dict(mode=mode, changed_files=len(changes)+len(removed),
                                  removed_files=len(removed), exported_files=exported)
