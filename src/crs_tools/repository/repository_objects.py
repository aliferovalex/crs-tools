"""Согласованное чтение статистики, описаний и нативных снимков CRS."""
import base64
import binascii
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

from crs_tools.repository import external_data
from crs_tools.repository.file_exchange import (NS, OutputSpace, RepositoryHTTPError, TransferLimitError,
                           inspect_xml, numeric_value, read_selected_objects, storage_decoder)
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.repository import repository_metadata
from crs_tools.runtime.platform_profiles import version_parts
from crs_tools.repository.repository_connection import DEPOT_INFO
from crs_tools.runtime import resource_limits as limits


Q = '{' + NS + '}'
STATISTICS = 'DevDepot_devObjectsStatistic'
BIND_INFOS = 'DevDepot_bindInfos'
DESCRIPTORS = 'DevDepot_versionObjects'
UPDATE = 'DevDepot_updateObjects'
UPDATE_INFO = 'DevDepot_updateInfo'
GET_VERSION = 'DevDepot_devObjectsVersionEx'
EMPTY_GRAPH = 'AgFTS2/0iI3BTqDV67a9oKcNs2GAgPe791dXG9TqEIMNkEggrgUA'
FIELDS = dict(id='id', classID='class_id', name='name', pos='pos', verNum='version',
              selfVerNum='own_version', parentID='parent_id', ownerID='owner_id',
              original='original', local='local', removed='deleted')
SNAPSHOT_BATCH_SIZE = 16


def checked_root(root):
    for node in root.iter():
        if node.tag in (Q + 'exc', Q + 'exception', Q + 'call_exception'):
            value = (node.get('value') or node.text or '').strip()
            if value:
                try:
                    value = base64.b64decode(value, validate=True).decode('utf-8-sig')
                except (binascii.Error, UnicodeError):
                    pass
                raise ValueError(value)
    if root.tag != Q + 'call_return' or any(n.get('value') not in ('true', '1') for n in root.findall(Q + 'ok')):
        raise ValueError('Сервер отклонил запрос.')
    return root


def _element(parent, name, **attrs):
    return ET.SubElement(parent, 'crs:' + name, attrs)


def _value(parent, name, value):
    _element(parent, name, value=str(value))


def _entry(parent, key):
    row = _element(parent, 'value')
    _value(row, 'first', key)
    return _element(row, 'second')


def numeric_field(node):
    if len(node):
        raise ValueError('Nested repository number')
    return numeric_value(node.get('value'), node.text)


def _description(row, *, allow_deleted=False):
    info = row.find(f'{Q}second/{Q}info')
    if info is None:
        raise ValueError('Missing object descriptor')
    result = {}
    for node in info.iter():
        key = FIELDS.get(node.tag.removeprefix(Q))
        if key is not None:
            if key in result:
                raise ValueError('Malformed object descriptor')
            if key in ('pos', 'version', 'own_version'):
                result[key] = numeric_field(node)
            elif 'value' in node.attrib:
                result[key] = node.attrib['value']
            else:
                raise ValueError('Malformed object descriptor')
    removed = result.get('deleted')
    if removed not in ('false', '0', 'true', '1'):
        raise ValueError('Invalid object deletion flag')
    deleted = removed in ('true', '1')
    if (set(result) != set(FIELDS.values()) and not (allow_deleted and deleted and 'id' in result)):
        raise ValueError('Incomplete object descriptor')
    for key in ('id', 'class_id', 'parent_id', 'owner_id'):
        if key in result:
            result[key] = str(UUID(result[key]))
    if result['id'] == native.ZERO:
        raise ValueError('Invalid object descriptor identity')
    for key in ('pos', 'version', 'own_version'):
        if key not in result:
            continue
        if not re.fullmatch(r'[0-9]{1,19}', result[key]):
            raise ValueError('Invalid object descriptor number')
        result[key] = int(result[key])
    for key in ('original', 'local'):
        if key not in result:
            continue
        if not re.fullmatch(r'[0-9a-fA-F]{40}', result[key]):
            raise ValueError('Invalid object descriptor version')
        result[key] = result[key].lower()
    if deleted and not allow_deleted:
        raise ValueError('Object descriptor is deleted')
    for key in FIELDS.values():
        result.setdefault(key, None)
    result['deleted'] = deleted
    return result


def public_description(description):
    return {key: value for key, value in description.items() if key != 'pos'}


def encoded_snapshot(index):
    return base64.b64encode(index.payloads.path.read_bytes()).decode('ascii')


class SnapshotBatchTooLarge(ValueError):
    pass


def _source_snapshot(index, oid, remaining):
    payloads = index.payloads
    single = len(index.entries) == 1
    _, (_, meta, body, streams) = index.entries[oid]
    # Check before loading large packed records. A split snapshot also needs a
    # fresh manifest and index, so enforce its exact size before base64 encoding.
    minimum = (payloads.path.stat().st_size if single else
               sum(payloads.entries[key][1] for key in {meta, body, *streams.values()}))
    if minimum <= remaining:
        raw = (payloads.path.read_bytes() if single else
               native.snapshot_storage(oid, payloads[meta], payloads[body], dict(index.stream_records(oid))))
        if len(raw) <= remaining:
            return raw
    raise SnapshotBatchTooLarge('Preparation snapshot batch exceeds storage_bytes')


class IncompleteSnapshotBatch(ValueError):
    """A valid snapshot response contained only part of the requested batch."""


class MissingSnapshotStream(ValueError):
    def __init__(self, object_id, stream):
        super().__init__('Requested external stream is absent from the source snapshot')
        self.object_id = object_id
        self.stream = stream


def _require_snapshot_streams(object_id, selected, versions):
    missing = selected - versions.keys()
    if missing:
        raise MissingSnapshotStream(object_id, min(missing))


def _write_description(parent, obj, requested=False, *, keep_local=False):
    identity = _element(parent, '_super')
    _value(identity, 'id', obj['id'])
    _value(identity, 'classID', obj['class_id'])
    for xml, value in (
        ('name', obj['name']), ('pos', obj['pos']), ('verNum', -1 if requested else obj['version']),
        ('selfVerNum', 0 if requested else obj['own_version']), ('parentID', obj['parent_id']),
        ('ownerID', obj['owner_id']),
    ):
        _value(parent, xml, value)
    versions = _element(parent, 'version')
    _value(versions, 'original', obj['original'])
    _value(versions, 'local', '0' * 40 if requested and not keep_local else obj['local'])
    _value(parent, 'removed', 'false')


def _snapshot_request(params, rows, version):
    _value(params, 'clientVerID', version)
    _element(params, 'data').text = EMPTY_GRAPH
    requested = _element(params, 'requested')
    for obj, _ in rows:
        _write_description(_entry(requested,obj['id']), obj, requested=True)
    changes = _element(params, 'changes')
    for obj,streams in rows:
        change = _entry(changes, obj['id'])
        _write_description(_element(change, '_super'), obj)
        externals = _element(change, 'externals')
        for name, stream_version in streams:
            prefix, dot, suffix = name.partition('.')
            if not dot or not suffix or str(UUID(prefix)) != prefix.lower():
                raise ValueError('Invalid external stream name')
            stream = _entry(externals, name)
            details = _element(stream, '_super')
            _value(details, 'name', name)
            _value(details, 'verID', stream_version)
            _value(stream, 'action', 1)


def _check_snapshot_descriptor(obj, metadata):
    identity = (obj['class_id'], obj['parent_id'], obj['owner_id'], obj['version'], obj['own_version'])
    actual = (*[str(UUID(native.val(metadata[i]))) for i in (2, 3, 4)],
              *[int(native.val(metadata[i])) for i in (5, 6)])
    if actual != identity or any(not repository_metadata.matches_version(metadata,i,obj[key])
                                 for i, key in ((7, 'original'), (8, 'local'))):
        raise ValueError('Snapshot does not match the descriptor')


class RepositoryAdvanced(ValueError):
    pass


class RepositoryObjects:
    def __init__(self, session, work):
        self.session = session
        self.work = Path(work)

    def _xml(self, method, build_params=None, *, authenticated=True, prepared_request=None, destination=None):
        path = self.work / 'response.xml' if destination is None else destination
        space = OutputSpace(self.work)
        with path.open('wb') as sink:
            def write(chunk):
                space.consume(len(chunk))
                sink.write(chunk)
            if prepared_request is None:
                self.session.receive(method, write, build_params, authenticated=authenticated)
            else:
                self.session.receive_prepared(method, prepared_request, write)
        return path

    def _statistics(self, object_ids, *, full, force_reference=False, zero_version_ids=(),
                    allow_all_zero_versions=False, versions_only=False):
        def params(root):
            references = _element(root, 'objRefs')
            # У захваченных объектов профиль 8.5.1 возвращает глобальный номер при отборе на сервере.
            if not full and object_ids is not None and len(object_ids) == 1 and (
                    force_reference or self._selects_statistics):
                _value(references, 'value', next(iter(object_ids)))
            _value(root, 'removed', 'false')

        wanted = sorted(object_ids) if object_ids is not None else None
        reply = inspect_xml(self._xml(STATISTICS, params), statistics=True, object_ids=wanted,
                            versions_only=versions_only)
        if versions_only:
            versions = reply['versions']
            candidates = versions.items()
        else:
            states = {row['id']: row for row in reply['states']}
            candidates = ((oid, row['version']) for oid, row in states.items())
        if any(version < 1 and not (version == 0 and (allow_all_zero_versions or oid in zero_version_ids))
               for oid, version in candidates):
            raise ValueError('Missing or invalid object version')
        return versions if versions_only else states

    @property
    def _selects_statistics(self):
        return version_parts(self.session.platform)[:3] > (8, 5, 1)

    def capture_state(self, oid, *, capture_version=False):
        return self._statistics({oid}, full=False, force_reference=capture_version).get(oid)

    def capture_states(self, object_ids):
        return self._statistics(object_ids, full=True) if object_ids else {}

    def locks(self, object_id=None):
        selected = {object_id} if object_id is not None else None
        states = self._statistics(selected, full=True, allow_all_zero_versions=True)
        return [dict(object_id=oid, user_id=str(UUID(row['user'])), version=row['version'],
                     captured_at=row['date_token'][1:])
                for oid, row in sorted(states.items()) if row['captured']]

    def sessions(self, *, include_offline=False):
        response = self.xml_reply(BIND_INFOS)
        groups = response.findall(Q + 'bindInfos')
        if len(groups) != 1:
            raise ValueError('Missing or ambiguous repository session list')
        grouped = {}
        bindings = set()
        for row in groups[0]:
            if row.tag != Q + 'value':
                raise ValueError('Invalid repository session row')
            fields = {}
            for key in ('userID', 'bindID', 'online'):
                nodes = row.findall(Q + key)
                if len(nodes) != 1 or 'value' not in nodes[0].attrib:
                    raise ValueError('Invalid repository session fields')
                fields[key] = nodes[0].get('value')
            user = str(UUID(fields['userID']))
            binding = str(UUID(fields['bindID']))
            online = fields['online']
            if user == native.ZERO or binding == native.ZERO or binding in bindings or online not in ('true', 'false', '1', '0'):
                raise ValueError('Duplicate or invalid repository session')
            bindings.add(binding)
            active = online in ('true', '1')
            if active or include_offline:
                counters = grouped.setdefault(user, dict(user_id=user, active_sessions=0, offline_sessions=0))
                counters['active_sessions' if active else 'offline_sessions'] += 1
        return [grouped[user] for user in sorted(grouped)]

    def descriptions(self, object_ids=None, *, allow_missing=False):
        return self.described_state(object_ids, allow_missing=allow_missing)[0]

    def _descriptor_rows(self, versions, *, read_reply):
        groups = defaultdict(set)
        for oid, version in versions.items():
            groups[version].add(oid)
        result = {}
        for version, group in groups.items():
            def consume(row):
                obj = _description(row)
                if obj['version'] != version:
                    raise ValueError('Object descriptor version differs from statistics')
                result[obj['id']] = obj
            read_selected_objects(read_reply(version), group, consume)
        if result.keys() != versions.keys():
            raise ValueError('Object set or version changed while reading descriptors')
        return result

    @contextmanager
    def pinned_descriptions(self, revision):
        """Reuse only unfiltered replies from one verified, body-reading operation."""
        if self._selects_statistics:
            yield self.descriptions
            return
        versions = self._statistics(None, full=True, allow_all_zero_versions=True, versions_only=True)
        requested = set()
        observed = {}
        with TemporaryDirectory(dir=self.work, prefix='descriptors-') as directory:
            replies = {}

            def reply(version):
                if version not in replies:
                    replies[version] = self._xml(DESCRIPTORS, lambda params: _value(params, 'verNum', version),
                                                 destination=Path(directory) / f'{version}.xml')
                return replies[version]

            def describe(ids, *, allow_missing=False):
                requested.update(ids)
                present = ids & versions.keys()
                if not allow_missing and present != ids:
                    raise ValueError('Missing object version')
                if any(versions[oid] < 1 for oid in present):
                    raise ValueError('Missing or invalid object version')
                missing = present - observed.keys()
                observed.update(self._descriptor_rows({oid: versions[oid] for oid in missing}, read_reply=reply))
                return {oid: observed[oid].copy() for oid in present}

            yield describe
            final = self._statistics(requested, full=True, allow_all_zero_versions=True, versions_only=True)
            if final != {oid: versions[oid] for oid in requested & versions.keys()}:
                raise ValueError('Object set or version changed while reading descriptors')
            self.check_version(revision)

    def described_state(self, object_ids, *, allow_missing, additional_ids=(), full_statistics=False,
                        allow_additional_version_zero=False):
        additional_ids = set(additional_ids)
        if object_ids is not None and not object_ids and not additional_ids:
            return {}, {}
        selected = None if object_ids is None else object_ids | additional_ids
        zero_version_ids = additional_ids if allow_additional_version_zero else ()
        before = self._statistics(selected, full=full_statistics or bool(additional_ids),
                                  zero_version_ids=zero_version_ids)
        existing = before.keys() - additional_ids
        if object_ids is not None and not allow_missing and existing != object_ids:
            raise ValueError('Missing object version')
        result = self._descriptor_rows({oid: row['version'] for oid, row in before.items() if oid in existing},
            read_reply=lambda version: self._xml(DESCRIPTORS, lambda params: _value(params, 'verNum', version)))
        after = self._statistics(selected, full=full_statistics or bool(additional_ids),
                                 zero_version_ids=zero_version_ids)
        if {key: row['version'] for key, row in after.items()} != {
                key: row['version'] for key, row in before.items()}:
            raise ValueError('Object set or version changed while reading descriptors')
        return result, after

    def xml_reply(self, method, build_params=None, *, authenticated=True, prepared_request=None):
        path = self._xml(method, build_params, authenticated=authenticated, prepared_request=prepared_request)
        inspect_xml(path)
        return ET.parse(path).getroot()

    def check_version(self, expected):
        if self.session.version() != expected:
            raise RepositoryAdvanced('Repository changed during object read')

    def depot_identifiers(self, *, include_root=True):
        return repository_metadata.depot_identifiers(self._xml(DEPOT_INFO).read_text(encoding='utf-8-sig'), include_root=include_root)

    def repository_id(self):
        return self.depot_identifiers(include_root=False)[0]

    def review_target(self, profile):
        return dict(profile=profile, url=self.session.url, repository=self.session.alias,
                    repository_id=self.repository_id(), platform=self.session.platform,
                    username=self.session.username)

    def download_context(self, version, path):
        path = Path(path)
        self.check_version(version)
        with storage_decoder(path, context=True) as (write, result):
            self.session.receive(UPDATE_INFO, write, lambda params: _value(params, 'verID', native.ZERO))
        try:
            self.check_version(version)
        except (ValueError, OSError):
            path.unlink(missing_ok=True)
            raise
        return {key: result[key] for key in ('bytes', 'sha256')}

    def context_graph(self, version):
        from crs_tools.repository.metadata_context import read_context_file
        path = self.work / 'graph.bin'
        return read_context_file(path, self.download_context(version, path))

    def context_delta(self, base, version, number):
        from crs_tools.repository.metadata_context import delta_objects
        from crs_tools.formats.native_metadata import guid

        base = guid(base)
        self.check_version(version)
        path = self.work / 'context-delta.bin'
        with storage_decoder(path,context=True,context_target=(number,version)) as (write,proof):
            self.session.receive(UPDATE_INFO,write,lambda params:_value(params,'verID',base))
        try:
            self.check_version(version)
            objects = delta_objects(FileStorage(path)) if proof['bytes'] else {}
            return objects, proof['removed'], proof['bytes']
        finally:
            path.unlink(missing_ok=True)

    def download_version(self, version, path):
        path = Path(path)
        with storage_decoder(path) as (write, result):
            self.session.receive(GET_VERSION, write, lambda params: _value(params, 'verNum', -1), automatic_size=True)
        try:
            self.check_version(version)
        except (ValueError, OSError):
            path.unlink(missing_ok=True)
            raise
        return dict(result, repository_version=version, code=200)

    def version_storage(self, version):
        self.check_version(version)
        path = self.work / 'version.bin'
        self.download_version(version, path)
        return path

    @staticmethod
    def _source_groups(selected, descriptions, streams):
        # A parent header may enumerate just its children in this RPC.
        # Compilation needs the same projection as an individual snapshot.
        group, parents = {}, set()
        for oid in selected:
            parent = descriptions[oid]['parent_id']
            if parent in group or oid in parents:
                yield group
                group, parents = {}, set()
            group[oid] = streams[oid]
            parents.add(parent)
        if group:
            yield group

    def sources(self, params, *, describe=None):
        from crs_tools.formats.native_metadata import guid
        version = self.session.version()
        expected = params.get('expected_repository_version')
        if expected is not None and guid(expected) != version:
            raise ValueError('Repository changed before reading preparation sources')
        selected = [guid(oid) for oid in params['snapshot_ids']]
        object_ids = set(selected)
        if len(object_ids) != len(selected):
            raise ValueError('Duplicate preparation source')
        streams = defaultdict(set)
        for item in params['streams']:
            owner, name = guid(item['owner_id']), item['name']
            if owner not in object_ids or name in streams[owner]:
                raise ValueError('Invalid preparation source stream selection')
            streams[owner].add(name)
        compact_inventory=params.get('include_inventory',False)
        if compact_inventory and (params.get('include_context',True) or len(object_ids)!=1 or streams):
            raise ValueError('Compact preparation requires exactly one body-only source')
        if compact_inventory:
            inventory = self.descriptions()
            descriptions = {oid: inventory[oid] for oid in selected if oid in inventory}
            if descriptions.keys() != object_ids:
                raise ValueError('Missing compact preparation source')
        else:
            descriptions = (describe or self.descriptions)(object_ids)
        snapshots = {}
        total_bytes = 0
        groups = self._source_groups(selected, descriptions, streams)
        for group in groups:
            with closing(self.readback_snapshots(descriptions, version, group)) as batch:
                for oid, index, _ in batch:
                    raw = _source_snapshot(index, oid, limits.get('storage_bytes') - total_bytes)
                    total_bytes += len(raw)
                    snapshots[oid] = base64.b64encode(raw).decode('ascii')
                    del raw
        result = dict(repository_id=self.repository_id(), repository=self.session.alias, platform=self.session.platform,
                      repository_version=version, repository_version_after=version, snapshots=snapshots,
                      descriptions=descriptions)
        if compact_inventory:
            result['inventory']=inventory
        if params.get('include_context', True):
            if params.get('context_file') is not None:
                result['context_artifact'] = self.download_context(version, params['context_file'])
                return result
            result['context'] = self.context_graph(version)
        self.check_version(version)
        return result

    def search(self):
        version = self.session.version()
        descriptions = self.descriptions()
        self.check_version(version)
        return dict(repository_version=version, objects=[public_description(obj) for obj in descriptions.values()])

    def describe(self, object_id, *, include_repository_id=False):
        version = self.session.version()
        description = self.descriptions({object_id})[object_id]
        result = dict(repository_version=version, description=public_description(description))
        if include_repository_id:
            result['repository_id'] = self.repository_id()
        self.check_version(version)
        return result

    def _receive_snapshots(self, path, rows, version):
        with storage_decoder(path, snapshot=True) as (write, _):
            self.session.receive(UPDATE, write,
                                 lambda params: _snapshot_request(params, rows, version))
        return external_data.VersionIndex(FileStorage(path))

    def _snapshot(self, obj, version, streams, filename, *, partial):
        index = self._receive_snapshots(self.work/filename, [(obj,streams)], version)
        if index.entries.keys() != {obj['id']}:
            raise ValueError('Snapshot does not match the requested object')
        _, docs, body, _ = next(external_data.iter_native(index, {obj['id']}, partial_externals=partial,
                                                        stream_filter=lambda oid, name: False))
        metadata = docs[0]
        _check_snapshot_descriptor(obj,metadata)
        return index, metadata, body

    def read_snapshot(self, description, version, *, with_streams, stream_names=()):
        oid = description['id']
        stem = oid + '-' + uuid4().hex
        index, metadata, body = self._snapshot(description, version, (), stem + '-body.bin', partial=True)
        streams = repository_metadata.stream_versions(metadata)
        selected = streams.keys() if with_streams else set(stream_names)
        _require_snapshot_streams(oid, selected, streams)
        if selected:
            request = [(name,streams[name]) for name in sorted(selected)]
            try:
                full, complete, complete_body = self._snapshot(description, version, request, stem + '-complete.bin',
                                                                partial=selected != streams.keys())
                actual_streams = full.entries[oid][1][3]
                if (body != complete_body or repository_metadata.revision(complete)!=repository_metadata.revision(metadata)
                        or repository_metadata.stream_versions(complete) != streams or actual_streams.keys() != selected):
                    raise ValueError('Snapshot changed while reading streams')
            finally:
                index.payloads.path.unlink(missing_ok=True)
            return full
        if not with_streams and index.entries[oid][1][3]:
            raise ValueError('Body-only snapshot unexpectedly includes external streams')
        return index

    def _validated_snapshot_batch(self, path, rows, version):
        index = self._receive_snapshots(path,[(obj,sorted(streams.items())) for obj,streams in rows],version)
        expected = {obj['id']:(obj,streams) for obj,streams in rows}
        if index.entries.keys()-expected.keys():
            raise ValueError('Snapshot batch contains unrequested objects')
        stamps = {}
        for oid,docs,_,_ in external_data.iter_native(index,partial_externals=True,
                                                     stream_filter=lambda oid,name:False):
            obj,streams = expected[oid]
            if len(docs)!=3:
                raise ValueError('Snapshot batch has invalid metadata documents')
            metadata = docs[0]
            _check_snapshot_descriptor(obj,metadata)
            _,(_,_,body_key,received) = index.entries[oid]
            versions = repository_metadata.stream_versions(metadata)
            if received.keys()!=streams.keys() or any(versions.get(key)!=stamp for key,stamp in streams.items()):
                raise ValueError('Snapshot batch streams differ from the request')
            stamps[oid] = body_key,repository_metadata.revision(metadata),versions
        if stamps.keys()!=expected.keys():
            raise IncompleteSnapshotBatch('Repository snapshot batch is incomplete')
        return index,stamps

    def cache_snapshots(self, descriptions, version, fetch, directory):
        """Read the exact streams selected by the cache plan at its target version."""
        rows = [(descriptions[row['object_id']],
                 {stream['name']:stream['version']
                  for stream in row['streams']}) for row in fetch]
        snapshots = {}
        for start in range(0,len(rows),SNAPSHOT_BATCH_SIZE):
            self._cache_snapshot_batch(rows[start:start+SNAPSHOT_BATCH_SIZE],version,directory,snapshots)
        return snapshots

    def _cache_snapshot_batch(self, rows, version, directory, snapshots):
        path = directory/(uuid4().hex+'.bin')
        try:
            index,_ = self._validated_snapshot_batch(path,rows,version)
        except RepositoryHTTPError as error:
            if len(rows)==1 or error.status!=413:
                raise
        except (TransferLimitError,IncompleteSnapshotBatch):
            if len(rows)==1:
                raise
        else:
            snapshots.update(dict.fromkeys(index.entries,index))
            return
        path.unlink(missing_ok=True)
        middle = len(rows)//2
        self._cache_snapshot_batch(rows[:middle],version,directory,snapshots)
        self._cache_snapshot_batch(rows[middle:],version,directory,snapshots)

    def readback_snapshots(self, descriptions, version, streams):
        ids = list(streams)
        for start in range(0,len(ids),SNAPSHOT_BATCH_SIZE):
            yield from self._readback_batch(ids[start:start+SNAPSHOT_BATCH_SIZE],descriptions,version,streams)

    def _readback_batch(self, ids, descriptions, version, streams):
        if len(ids)==1:
            oid,=ids
            index = self.read_snapshot(descriptions[oid],version,with_streams=False,stream_names=streams[oid])
            try:
                yield oid,index,None
            finally:
                index.payloads.path.unlink(missing_ok=True)
            return

        try:
            with TemporaryDirectory(prefix='readback-',dir=self.work) as temporary:
                folder = Path(temporary)
                base,stamps = self._validated_snapshot_batch(folder/'bodies.bin',[(descriptions[oid],{}) for oid in ids],version)
                requests = []
                for oid in ids:
                    _, _, versions = stamps[oid]
                    selected = streams[oid]
                    _require_snapshot_streams(oid, selected, versions)
                    if selected:
                        requests.append((descriptions[oid],{name:versions[name] for name in selected}))
                if requests:
                    complete,observed = self._validated_snapshot_batch(folder/'streams.bin',requests,version)
                    if any(stamps[oid]!=item for oid,item in observed.items()):
                        raise ValueError('Snapshot batch changed while reading streams')
                for oid in ids:
                    index = complete if streams[oid] else base
                    yield oid,index,index.entries.keys()
            return
        except RepositoryHTTPError as error:
            if error.status!=413:
                raise
        except (TransferLimitError,IncompleteSnapshotBatch):
            pass
        middle = len(ids)//2
        yield from self._readback_batch(ids[:middle],descriptions,version,streams)
        yield from self._readback_batch(ids[middle:],descriptions,version,streams)
