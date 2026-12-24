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
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage, publish_new
from crs_tools.metadata import native_streams
from crs_tools.changes import packet_builder
from crs_tools.cache import repository_cache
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


def target_records(repository,descriptors,owners,reused,version,directory,*,complete=None):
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
    records={}
    downloaded=set()
    for oid,index in snapshots.items():
        _,(_,metadata,body,streams)=index.entries[oid]
        header=repository_metadata.documents(index.payloads[metadata],oid)[0]
        if repository_metadata.revision(header)!='6' or repository_metadata.stream_versions(header)!=expected[oid]:
            raise ValueError('CFE refresh target stream versions changed during reading')
        if streams.keys()!=expected[oid].keys()-reused.keys():
            raise ValueError('CFE refresh target returned an unexpected stream set')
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


def current_archive(repository, binding, config, work, *, output=None, base=None,
                    expected_root=None, compiler_scope=False):
    """Resolve the current full CFE and its wire evidence in private storage."""
    version = binding['repository_version']
    store = None
    archive = work/'cached-version.bin'
    if config.get('shared_native_directory'):
        from crs_tools.cache.shared_extension import ExtensionCache
        store = ExtensionCache(config, binding)
    hit = store is not None and store.restore(archive, root=expected_root)
    if not hit:
        archive = repository.version_storage(version)
    result = None
    if base is None:
        result = from_archive(repository, output, binding, archive, expected_root=expected_root,
                              compiler_scope=compiler_scope)
        base = output
    if store is not None and not hit:
        verified = extension_repository_base.bind(extension_image.read(base), archive, source=base)
        if expected_root is not None and verified.root_id != expected_root:
            raise ValueError('CFE archive belongs to another configuration root')
        repository.check_version(version)
        store.publish(verified)
    return archive, result


def refresh(repository,source,output,*,source_archive=None,expected=None,config=None):
    output=Path(output)
    source=Path(source) if source is not None else None
    image=extension_image.read(source) if source else None
    if image is None and source_archive is not None:
        raise ValueError('An archive requires a source CFE')
    archive=extension_repository_base.bind(image,source_archive,source=source) if source_archive is not None else None
    binding=repository_cache.repository_binding(repository)
    if expected and any(binding[k]!=expected[k] for k in ('repository_id','repository_version')):
        raise ValueError('Extension changed after synchronization preview')
    version=binding['repository_version']
    if image is None:
        return current_archive(repository,binding,config or {},output.parent,output=output,
                               expected_root=(expected or {}).get('root_id'))[1]
    rows=inventory(repository,version)
    if image.manifest.root_id!=rows[2]:
        raise ValueError('CFE refresh template belongs to another configuration root')
    return _assemble(repository,output,binding,rows,source=source,image=image,archive=archive)


def from_archive(repository,output,binding,storage,*,expected_root=None,compiler_scope=False,history_number=None):
    # The same pinned archive supplies every member and the commit proof.
    complete=external_data.version_index(FileStorage(storage))
    rows=inventory_rows((oid,docs) for oid,docs,_,_ in
        external_data.iter_native(complete,stream_filter=lambda *_:False))
    if expected_root is not None and rows[2]!=expected_root:
        raise ValueError('CFE archive belongs to another configuration root')
    return _assemble(repository,output,binding,rows,complete=complete,compiler_scope=compiler_scope,
                     history_number=history_number)


def _assemble(repository,output,binding,rows,*,source=None,image=None,archive=None,complete=None,compiler_scope=False,
              history_number=None):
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
        result=dict(binding,root_id=root,base_cfe=str(output),sha256=file_digest(candidate),
                    bytes=candidate.stat().st_size,fetched_bodies=len(descriptors),
                    fetched_streams=sorted(downloaded),reused_streams=sorted(reused),
                    fetched_stream_bytes=sum(packed[name].size for name in downloaded),
                    reused_stream_bytes=sum(packed[name].size for name in reused))
        if history_number is None:
            repository.check_version(version)
        else:
            from crs_tools.changes.native_history import History
            history = History(repository.session, repository.work)
            history.check_version_identities({history_number: version}, first=history_number, last=history_number)
        publish_new(candidate,output)
    return result
