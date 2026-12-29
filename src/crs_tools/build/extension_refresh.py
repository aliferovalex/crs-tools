"""Refresh a pinned revision 6 CFE while reusing verified packed streams."""

import hashlib
import os
import zlib
from contextlib import nullcontext
from collections import defaultdict
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.changes import extension_image
from crs_tools.changes import extension_repository_base
from crs_tools.changes import serialization_context
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_object_reader
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage, publish_new, write as write_storage
from crs_tools.metadata import native_streams
from crs_tools.changes import packet_builder
from crs_tools.cache import extension_dependencies, repository_cache
from crs_tools.repository import repository_metadata
from crs_tools.runtime.resource_limits import file_digest


def inventory(repository,version):
    return inventory_rows(metadata_context.iter_context_objects(repository.context_graph(version)))


def inventory_rows(rows):
    descriptors,streams,roots=descriptor_rows(rows)
    if len(roots)!=1 or descriptors[roots[0]]['class_id']!=metadata_identifiers.class_id('Configuration'):
        raise ValueError('CFE refresh requires one configuration root')
    return descriptors,streams,roots[0]


def descriptor_rows(rows):
    descriptors={}
    streams={}
    roots=[]
    for oid,docs in rows:
        header=docs[0]
        if repository_metadata.revision(header)!='6':
            raise ValueError('CFE refresh requires repository metadata revision 6')
        row=packet_builder.describe_header(header)
        row.update(version=int(native.val(header[5])),own_version=int(native.val(header[6])),deleted=False)
        descriptors[oid]=row
        external=repository_metadata.stream_versions(header)
        if native_streams.select(header,external)!=external.keys() or streams.keys() & external.keys():
            raise ValueError('CFE refresh found ambiguous target stream ownership')
        streams.update({name:(oid,token) for name,token in external.items()})
        if row['parent_id']==native.ZERO:
            roots.append(oid)
    if descriptors.keys() & streams.keys():
        raise ValueError('CFE refresh found a stream and body with the same key')
    return descriptors,streams,roots


def candidate_streams(owners,image,source_records,archive):
    """Use actual packed content hashes, independently of owner body versions."""
    for name,(oid,token) in owners.items():
        if archive is not None and archive.owners.get(name.partition('.')[0])==oid:
            refs=archive.index.entries[oid][1][3]
            if refs.get(name)==token:
                yield name,partial(archive.index.payloads.__getitem__,token)
                continue
        if image.manifest.entries.get(name)==bytes.fromhex(token):
            yield name,partial(source_records.packed,name)


def _target_snapshots(repository,descriptors,owners,reused,version,directory,*,complete=None):
    expected=defaultdict(dict)
    for name,(oid,token) in owners.items():
        expected[oid][name]=token
    if complete is None:
        requests=[dict(object_id=oid, streams=[dict(name=name,version=token)
                   for name,token in expected[oid].items() if name not in reused]) for oid in descriptors]
        snapshots=repository.cache_snapshots(descriptors,version,requests,directory)
    else:
        snapshots=dict.fromkeys(complete.entries,complete)
    if snapshots.keys()!=descriptors.keys():
        raise ValueError('CFE refresh target snapshot set differs from its inventory')
    for oid,index in snapshots.items():
        _,(_,metadata,body,streams)=index.entries[oid]
        header=repository_metadata.documents(index.payloads[metadata],oid)[0]
        if repository_metadata.revision(header)!='6' or repository_metadata.stream_versions(header)!=expected[oid]:
            raise ValueError('CFE refresh target stream versions changed during reading')
        if (streams.keys()!=expected[oid].keys()-reused.keys()
                or any(token!=expected[oid][key] for key,token in streams.items())):
            raise ValueError('CFE refresh target returned an unexpected stream set')
    return snapshots


def target_records(repository,descriptors,owners,reused,version,directory,*,complete=None):
    snapshots=_target_snapshots(repository,descriptors,owners,reused,version,directory,complete=complete)
    records={}
    downloaded=set()
    for oid,index in snapshots.items():
        _,(_,_,body,streams)=index.entries[oid]
        records[oid]=partial(index.payloads.__getitem__,body)
        for name,digest in streams.items():
            records[name]=partial(index.payloads.__getitem__,digest)
        downloaded.update(streams)
    return records,downloaded


def prepare_members(readers,owners):
    packed,decoded,checksums={},{},{}
    for name,read in readers.items():
        raw=read()
        checksum=hashlib.sha1(raw).digest()
        if name in owners:
            repository_cache.check_packed_stream(name,owners[name][1],checksum.hex())
        packed[name]=cf_records.RecordUpdate(len(raw),repository_cache.digest(raw),read)
        # Container output copies these packed bytes directly. Validate DEFLATE
        # and account for decoded size without materializing large resources.
        try:
            size,digest=native.inflated_fingerprint(raw)
        except (ValueError,zlib.error) as error:
            raise ValueError('Invalid or oversized CFE member: '+name) from error
        decoded[name]=cf_records.RecordUpdate(size,digest,
                                                partial(inflate_member,packed[name],name))
        checksums[name]=checksum
    return packed,decoded,checksums


def inflate_member(record,name):
    return native.inflate(record.load(name))


def manifest(source,image,root_body,platform,checksums,*,root=None,compiler_scope=False):
    if image is not None:
        root=image.manifest.root_id
    documents=extension_image.validate_root(root_body,root)
    storage_format=extension_image.root_storage_format(documents,root,platform,designer_export=image is None)
    current=extension_image.collection_features(documents)
    if image is None:
        raw=extension_image.initial_manifest(root,storage_format,checksums,compiler_scope=compiler_scope)
        features=tuple(sorted(current))
        return extension_image.manifest_with_features(raw,storage_format,features),features
    if storage_format!=image.manifest.storage_format:
        raise ValueError('CFE refresh target storage format differs from the template')
    cleared=image.collection_features-current
    retained=tuple(feature for feature in image.manifest.required_features if feature not in cleared)
    features=retained+tuple(sorted(current-image.collection_features-set(retained)))
    with source.open('rb') as handle:
        if extension_image.stamp(os.fstat(handle.fileno()))!=image.stamp:
            raise ValueError('CFE refresh template changed during reading')
        raw=extension_image.decoded(extension_image.container_at(handle).files[extension_image.MANIFEST])
    raw=extension_image.updated_manifest(raw,checksums,image.records.keys()-checksums.keys(),
                                        added=checksums.keys()-image.records.keys())
    if features!=image.manifest.required_features:
        raw=extension_image.manifest_with_features(raw,storage_format,features)
    return raw,features


def _delta_metadata(oid, docs, body, old, root):
    """updateInfo lists only changed children. The addressed snapshot can omit all."""
    header = list(docs[0])
    previous = None
    if oid in old.entries:
        _, (_, key, old_body, _) = old.entries[oid]
        previous = repository_metadata.documents(old.payloads[key], oid)[0]
    if oid == root or metadata_context.children(header) or (previous and metadata_context.children(previous)):
        label = metadata_identifiers.class_labels().get(native.val(header[2]))
        if not label:
            raise ValueError('Unknown CFE collection owner class: '+oid)
        kind = native_streams.family(label)

        def groups(packed):
            documents = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
            return native_object_reader.stored_collections(documents, kind)

        target = groups(body)
        metadata_context.child_group_proof(header, target, addressed=True)
        if previous is None:
            header[12] = metadata_context.children_row(target)
        else:
            header[12] = metadata_context.reconcile_children(previous, groups(old.payloads[old_body]), target)
    return header, native.text_bytes([header, *docs[1:]])


def _delta_archive(repository, prior, source, binding, archive, retain_previous=None):
    delta = repository_cache.read_delta(repository, prior, binding)
    return apply_delta(repository, prior, source, binding['repository_version'], archive, delta, retain_previous)


def apply_delta(repository, prior, source, version, archive, delta, retain_previous=None):
    """Rebuild the complete local proof from verified rows and addressed snapshots."""
    old = external_data.VersionIndex(FileStorage(source))
    return merge_delta(repository, prior, old, version, archive.parent, delta, archive, retain_previous)


def _registration(oid, header, streams):
    if (repository_metadata.revision(header) != '6' or repository_metadata.stream_versions(header) != streams
            or native_streams.select(header, streams) != streams.keys()):
        raise ValueError('Invalid historical CFE stream ownership: ' + oid)
    packet_builder.describe_header(header)
    int(native.val(header[5]))
    int(native.val(header[6]))
    return (native.val(header[3]), native.val(header[2]), metadata_context.children(header),
            native_streams.identities(header))


def merge_delta(repository, prior, old, version, folder, delta, archive=None, retain_previous=None):
    """Apply the same registrations and addressed snapshots to a file or a private SQLite step."""
    base = prior['repository_version']
    changed, removed, details = delta
    removed = set(removed)
    root = prior['root_id']
    store = old.payloads if archive is None else None
    if changed.keys() & removed or root in removed or not removed <= old.entries.keys():
        raise ValueError('Inconsistent CFE updateInfo removals')
    descriptors, owners, roots = descriptor_rows(changed.items())
    if roots != ([root] if root in changed else []):
        raise ValueError('CFE delta changed the configuration root')
    reused = {key: token for key, (oid, token) in owners.items()
              if oid in old.entries and old.entries[oid][1][3].get(key) == token}
    fetched = owners.keys() - reused.keys()
    order = [oid for oid in old.entries if oid not in removed]
    order.extend(oid for oid in descriptors if oid not in old.entries)
    manifest = [native.atom(0), native.atom(len(order))]

    def payloads():
        registered = {}
        parents = {}
        identities = set()
        names = set(order)
        for oid in order:
            index = snapshots.get(oid, old)
            _, (_, meta, body, streams) = index.entries[oid]
            if store is not None and oid not in changed and meta in store.headers:
                registration = store.headers[meta]
            else:
                raw = index.payloads[meta]
                header = repository_metadata.documents(raw, oid)[0]
                if oid in changed:
                    serialization_context.validate_metadata(header, changed[oid][0], oid)
                    header, raw = _delta_metadata(oid, changed[oid], index.payloads[body], old, root)
                    meta = hashlib.sha1(raw).hexdigest()
                    streams = repository_metadata.stream_versions(header)
                if store is None or oid in changed:
                    yield meta, raw, False
                    yield body, index.payloads[body], True
                if store is None:
                    registration = native.val(header[3]), native.val(header[2]), metadata_context.children(header), ()
                else:
                    registration = store.headers[meta] = _registration(oid, header, streams)
            parent, cls, children, owned = registration
            if store is not None:
                if identities.intersection(owned) or names.intersection(streams):
                    raise ValueError('Ambiguous historical CFE stream owner')
                identities.update(owned)
                names.update(streams)
                if oid == root and (parent != native.ZERO or cls != metadata_identifiers.class_id('Configuration')):
                    raise ValueError('Invalid historical CFE root')
            if oid != root:
                parents[oid] = parent, cls
            for child, child_class in children:
                if child in registered:
                    raise ValueError('Duplicate CFE child registration')
                registered[child] = oid, child_class
            manifest.extend((native.atom(oid), native.atom(meta, True), native.atom(body, True),
                             native.atom(len(streams))))
            for key, token in streams.items():
                manifest.extend((native.atom(key, True), native.atom(token, True)))
                if store is None or key in fetched:
                    yield token, (old if key in reused else index).payloads[token], True
        if registered != parents:
            raise ValueError('CFE delta differs from child registrations')

    with TemporaryDirectory(prefix='cfe-delta-', dir=folder) as temp:
        snapshots = _target_snapshots(repository, descriptors, owners, reused, version, Path(temp))
        if store is None:
            write_storage(archive, (raw for _, raw, _ in payloads()), lambda: native.text_bytes([manifest]), file_backed=True)
        else:
            for key, raw, compressed in payloads():
                store.put(key, raw, compressed=compressed)
            store.advance(manifest)
    if retain_previous and not removed and changed:
        # Keep the existing file-backed index only until this component has been projected.
        retain_previous(base, old)
    return dict(details, base_version=base, removed_ids=sorted(removed), fetched_ids=sorted(changed),
                fetched_bodies=len(changed), fetched_streams=sorted(fetched))


def module_inputs(work, delta, indexes=None):
    """Read the same pair of pinned versions for SQLite and file-backed projections."""
    ids = set(delta['fetched_ids'])
    old, new = indexes or (external_data.VersionIndex(FileStorage(work/name))
                           for name in ('prior-version.bin','cached-version.bin'))
    if not ids <= old.entries.keys():
        return None

    def rows(index):
        return {oid:repository_metadata.documents(index.payloads[key], oid)
                for oid,key,_,_ in index.select(ids)}

    before, after = rows(old), rows(new)
    if any(any(native.render(before[oid][0][i]) != native.render(after[oid][0][i])
               for i in (1,2,3,4,9,10)) for oid in ids):
        return None

    def fetch(previous, tokens, skipped):
        index = old if previous else new
        read = index.payloads.__getitem__
        records = {}
        for oid,_,body,streams in index.select(ids):
            records[oid] = partial(read, body)
            for key, token in streams.items():
                if key not in skipped:
                    records[key] = partial(read, token)
        return records

    return after, fetch


def _native_archive(archive, platform, expected_root):
    """Validate the prospective configinfo directly from checked wire keys."""
    verified = extension_repository_base.inspect_archive(archive)
    root = verified.root_id
    if expected_root is not None and root != expected_root:
        raise ValueError('CFE archive belongs to another configuration root')
    _check_manifest(verified.index, root, platform)
    return verified


def _check_manifest(index, root, platform):
    checksums = {}
    for oid, _, body, streams in index.select(None):
        checksums[oid] = bytes.fromhex(body)
        for name, key in streams.items():
            checksums[name] = bytes.fromhex(key)
    root_body = native.inflate(index.payloads[checksums[root].hex()])
    raw, features = manifest(None, None, root_body, platform, checksums, root=root)
    actual = extension_image.parse_manifest(raw)
    if actual.root_id != root or actual.entries != checksums or actual.required_features != features:
        raise ValueError('Native CFE differs from its verified inventory')


def projection_records(index, root, platform):
    """Only ownership and wire keys are needed for direct XML projection."""
    _check_manifest(index, root, platform)
    rows = {}
    enum_class = metadata_identifiers.class_id('Enum')
    for oid, meta, body, streams in index.select(None):
        parent, cls = index.payloads.headers[meta][:2]
        # enum_reference uses generated type candidates before verifying the Ref slot and XML.
        facts = extension_dependencies.extract(native.inflate(index.payloads[body]), True) if cls == enum_class else None
        rows[oid] = [body, None, oid, parent, cls, facts]
        for name, token in streams.items():
            rows[name] = [token, None, oid, parent, cls, None]
    return rows, lambda name: native.inflate(index.payloads[rows[name][0]])


def current_archive(repository, binding, config, work, *, output=None, base=None,
                    expected_root=None, compiler_scope=False, cached_only=False, retain_previous=None):
    """Resolve the wire archive. Without an output or template only update SQLite."""
    version = binding['repository_version']
    store = None
    archive = work/'cached-version.bin'
    if config.get('shared_native_directory'):
        from crs_tools.cache.shared_extension import ExtensionCache
        store = ExtensionCache(config, binding)
    native_only = base is None and output is None
    if native_only and store is None:
        raise ValueError('Native CFE refresh requires a shared cache')
    prior = work/'prior-version.bin'
    hit = store is not None and store.restore(archive, root=expected_root, previous_output=prior)
    delta = None
    if not hit and store is not None and store.prior:
        expected_root = store.prior['root_id']
        delta = _delta_archive(repository, store.prior, prior, binding, archive, retain_previous)
    elif not hit and cached_only:
        return None, None
    elif not hit:
        archive = repository.version_storage(version)
    result = None
    if native_only:
        result = dict(binding, **(delta or {}))
        if hit and not store.needs_index:
            repository.check_version(version)
            return archive, dict(result, root_id=store.prior['root_id'],
                                 archive_sha256=store.prior['objects']['sha256'])
    elif base is None:
        result = from_archive(repository, output, binding, archive, expected_root=expected_root,
                              compiler_scope=compiler_scope, delta=delta)
        base = output
    if store is not None and (not hit or store.needs_index):
        if native_only:
            verified = _native_archive(archive, binding['platform'], expected_root)
            result.update(root_id=verified.root_id, archive_sha256=verified.sha256)
        else:
            verified = extension_repository_base.bind(extension_image.read(base), archive, source=base)
        if expected_root is not None and verified.root_id != expected_root:
            raise ValueError('CFE archive belongs to another configuration root')
        repository.check_version(version)
        from crs_tools.changes.native_history import preview_numbers
        number = delta['target_number'] if delta else preview_numbers(binding).get(version)
        if hit and number is None:
            number = store.prior.get('repository_number')
        store.publish(verified, number=number)
    return archive, result


def refresh(repository,source,output,*,source_archive=None,expected=None,config=None,cached_only=False,work=None,
            retain_previous=None):
    if output is None:
        if work is None or source is not None:
            raise ValueError('Native CFE refresh requires a work directory and no template')
        work=Path(work)
    else:
        output=Path(output)
        work=output.parent
    source=Path(source) if source is not None else None
    image=extension_image.read(source) if source else None
    if image is None and source_archive is not None:
        raise ValueError('An archive requires a source CFE')
    archive=extension_repository_base.bind(image,source_archive,source=source) if source_archive is not None else None
    binding=repository_cache.repository_binding(repository)
    if expected and (any(binding[k]!=expected[k] for k in ('repository_id','repository_version'))
                     or expected.get('platform', binding['platform']) != binding['platform']):
        raise ValueError('Extension changed after synchronization preview')
    version=binding['repository_version']
    if image is None:
        expected = expected or {}
        root = expected.get('root_id') or (expected.get('prior') or {}).get('root_id')
        return current_archive(repository,binding,config or {},work,output=output,cached_only=cached_only,
                               expected_root=root,retain_previous=retain_previous)[1]
    rows=inventory(repository,version)
    if image.manifest.root_id!=rows[2]:
        raise ValueError('CFE refresh template belongs to another configuration root')
    return _assemble(repository,output,binding,rows,source=source,image=image,archive=archive)


def materialize_cached(repository, output, result):
    """Build the Designer input only if the projection could not satisfy the request."""
    archive = output.parent/'cached-version.bin'
    if file_digest(archive) != result['archive_sha256']:
        raise ValueError('CFE archive changed before XML export')
    binding = {key:result[key] for key in ('repository_id','repository_version','platform')}
    return from_archive(repository, output, binding, archive, expected_root=result['root_id'],
                        delta=result if 'base_version' in result else None)


def from_archive(repository,output,binding,storage,*,expected_root=None,compiler_scope=False,history_number=None,
                 delta=None):
    # The same pinned archive supplies every member and the commit proof.
    complete=storage if isinstance(storage, external_data.VersionIndex) else external_data.version_index(FileStorage(storage))
    rows=inventory_rows((oid,docs) for oid,docs,_,_ in
        external_data.iter_native(complete,stream_filter=lambda *_:False))
    if expected_root is not None and rows[2]!=expected_root:
        raise ValueError('CFE archive belongs to another configuration root')
    return _assemble(repository,output,binding,rows,complete=complete,compiler_scope=compiler_scope,
                     history_number=history_number,delta=delta)


def _assemble(repository,output,binding,rows,*,source=None,image=None,archive=None,complete=None,compiler_scope=False,
              history_number=None,delta=None):
    descriptors,owners,root=rows
    version=binding['repository_version']
    with (extension_image.open_records(source,image) if image else nullcontext()) as source_records, \
            TemporaryDirectory(prefix='cfe-refresh-',dir=output.parent) as folder:
        work=Path(folder)
        reused=dict(candidate_streams(owners,image,source_records,archive)) if image else {}
        records,downloaded=target_records(repository,descriptors,owners,reused,version,work,complete=complete)
        packed,decoded,checksums=prepare_members({**records,**reused},owners)
        raw,features=manifest(source,image,decoded[root].load(root),binding['platform'],checksums,
                              root=root,compiler_scope=compiler_scope)
        decoded[extension_image.MANIFEST]=raw
        candidate=work/'baseline.cfe'
        cf_records.write_container_image(candidate,decoded,{extension_image.MANIFEST},
                                            file_backed=True,packed_members=packed)
        actual=extension_image.read(candidate)
        if (actual.manifest.root_id!=root or (image and actual.manifest.identity!=image.manifest.identity)
                or actual.manifest.entries!=checksums
                or actual.manifest.required_features!=features):
            raise ValueError('Refreshed CFE differs from its verified inventory')
        if delta is not None:
            downloaded = set(delta['fetched_streams'])
            reused = owners.keys() - downloaded
        result=dict(binding,root_id=root,base_cfe=str(output),sha256=file_digest(candidate),
                    bytes=candidate.stat().st_size,fetched_bodies=len(descriptors),
                    fetched_streams=sorted(downloaded),reused_streams=sorted(reused),
                    fetched_stream_bytes=sum(packed[name].size for name in downloaded),
                    reused_stream_bytes=sum(packed[name].size for name in reused))
        if delta is not None:
            result.update(delta)
        if history_number is None:
            repository.check_version(version)
        else:
            from crs_tools.changes.native_history import History
            history = History(repository.session, repository.work)
            history.check_version_identities({history_number: version}, first=history_number, last=history_number)
        publish_new(candidate,output)
    return result
