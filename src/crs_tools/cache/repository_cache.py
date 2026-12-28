"""Incremental native CF cache. Never compile XML or modify a repository here."""
import base64
from collections.abc import Callable, Mapping
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import uuid

from crs_tools.repository import external_data
from crs_tools.storage import cf_integrity
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as s
from crs_tools.changes import packet_builder
from crs_tools.repository import repository_metadata
from crs_tools.repository.repository_metadata import identity
from crs_tools.repository.cf_versions import (
    SERVICE, digest, record_versions, service_versions, validate_inventory, version_bytes, versions,
)
from crs_tools.storage.frozen_inputs import file_stamp as cf_stamp
from crs_tools.changes import serialization_context
from crs_tools.runtime import platform_profiles
from crs_tools.metadata import native_streams
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage import workspace_index
from crs_tools.formats.native_storage_file import FileStorage, write as write_storage


_verified_cf = ContextVar('verified_cf', default=None)


@contextmanager
def verified_generations():
    """Keep immutable-file proofs for one workspace transition only."""
    proofs = _verified_cf.get()
    if proofs is None:
        proofs = {}
    token = _verified_cf.set(proofs)
    def check():
        for path, (stamp, _) in proofs.items():
            if stamp != cf_stamp(path):
                raise ValueError('CF generation changed during workspace refresh')
    try:
        yield check
    finally:
        _verified_cf.reset(token)


def cf_digest(path):
    proofs = _verified_cf.get()
    if proofs is None:
        return limits.file_digest(path)
    stamp = cf_stamp(path)
    if path not in proofs:
        checksum = limits.file_digest(path)
        proofs[path] = stamp, checksum
    if proofs[path][0] != cf_stamp(path):
        raise ValueError('CF generation changed during workspace refresh')
    return proofs[path][1]


@contextmanager
def preparation_generation(basis):
    """Only partial preparation may import a persistent proof into its own scope."""
    token = _verified_cf.set({})
    try:
        if not basis.get('base_cf') or not basis.get('cf_sha256'):
            yield
            return
        path = Path(basis['base_cf'])
        expected = basis['cf_sha256']
        with cf_integrity.pin(path) as evidence:
            if evidence:
                if evidence.matches(expected):
                    _verified_cf.get()[path] = cf_stamp(path), expected
                elif cf_digest(path) == expected:
                    evidence.remember(expected)
                else:
                    raise ValueError('Frozen baseline CF was modified')
            yield
    finally:
        _verified_cf.reset(token)


def published_digest(path):
    """Seed the next preparation only from a new full hash under the read guard."""
    if path in (_verified_cf.get() or {}):
        return cf_digest(path)
    with cf_integrity.pin(path) as evidence:
        checksum = cf_digest(path)
        if evidence:
            evidence.remember(checksum)
        return checksum


def advance_versions(service, records, entries, *, previous=None):
    """Retain root and format tokens, bind header and versions to the new inventory."""
    if previous is None:
        previous=versions(service['versions'])
    values={name:repository_metadata.compiler_uuid(value) for name,value in record_versions(records).items()}
    for name in SERVICE|{''}:values[name]=previous[name]
    payload_digest=b''.join(key.encode()+b'\0'+value.encode() for key,value in sorted(entries.items()) if key!='versions')
    revision_map=json.dumps({key:value for key,value in values.items() if key not in ('','versions')},sort_keys=True).encode()
    anchor=digest(payload_digest+b'\0'+revision_map)
    values['versions']=str(uuid.uuid5(uuid.NAMESPACE_OID,anchor))
    values['']=str(uuid.uuid5(uuid.NAMESPACE_OID,'header:'+anchor))
    raw = version_bytes(values)
    service['versions'] = raw
    entries['versions'] = digest(raw)
    return raw


def native_record(payloads,key,decoded):
    return cf_records.RecordUpdate(len(decoded),digest(decoded),lambda:s.inflate(payloads[key]))


def inventory(context,*,compact=False):
    return _inventory(metadata_context.iter_context_objects(context),compact=compact)


def record_descriptor(m):
    if repository_metadata.revision(m)=='6':
        original,local=(repository_metadata.version_bytes(m,slot).hex() for slot in (7,8))
        streams=repository_metadata.stream_versions(m)
    else:
        original,local=(s.guid(s.val(m[slot])) for slot in (7,8))
        streams=serialization_context.external_versions(m[11])
    if native_streams.select(m,streams)!=set(streams):raise ValueError('Invalid cache stream ownership')
    return dict(local=local,original=original,
                class_id=s.val(m[2]),parent_id=s.val(m[3]),externals=streams)


def _inventory(entries,*,compact=False,base=None,removed=frozenset()):
    objects={};roots=[];records={};names=set();identities={}
    for oid,docs in entries:
        m=docs[0]
        if s.val(m[3])==s.ZERO:roots.append(oid)
        for value in native_streams.identities(docs[0]):
            if value in identities:raise ValueError('Ambiguous cache stream owner identity')
            identities[value]=oid
        records[oid]=record_descriptor(m)
        streams=records[oid]['externals']
        if names.intersection(streams):raise ValueError('Invalid cache stream ownership')
        if oid in names:raise ValueError('Duplicate cache entry')
        names.update(streams);names.add(oid)
        if compact:
            # Bootstrap compares precisely fields 0..11 against the complete
            # version; remaining documents/maps are not used by that operation.
            # Shape and stream-owner maps were validated before discarding them.
            m[12:]=[None]*5
            objects[oid]=[m]
        else:objects[oid]=docs
    if base is not None:
        if records.keys() & removed:raise ValueError('updateInfo both changes and removes an object')
        records={**{oid:row for oid,row in base.items() if oid not in removed},**records}
        roots=[oid for oid,row in records.items() if row['parent_id']==s.ZERO]
        if len(record_versions(records))!=len(records)+sum(len(row['externals']) for row in records.values()):
            raise ValueError('updateInfo creates ambiguous CF record ownership')
        if any(row['parent_id'] in removed for row in records.values()):
            raise ValueError('updateInfo retains an object with a removed parent')
    if len(roots)!=1:raise ValueError('Cache requires exactly one configuration root')
    return roots[0],records,objects


def validate_image(image,root,records):
    return validate_inventory(image,image,root,records)


def version_image(index, root, records, objects, platform):
    """Construct a CF image from a complete archive bound to checked metadata."""
    file_backed=isinstance(index.payloads,FileStorage)
    budget=limits.get('image_bytes',cf_records.MAX_IMAGE_BYTES,file_backed=file_backed)
    image={};packed_streams={};decoded_bytes=0

    def add(name,value):
        nonlocal decoded_bytes
        decoded_bytes+=value.size if isinstance(value,cf_records.RecordUpdate) else len(value)
        if budget is not None and decoded_bytes>budget:raise ValueError('Oversized decoded initial CF image')
        if name in image:raise ValueError('Duplicate initial CF member')
        image[name]=value

    for oid,saved,body,_ in external_data.iter_native(index,set(objects),stream_filter=lambda *_:False):
        serialization_context.validate_metadata(saved[0],objects[oid][0],oid,'Initial repository data/context mismatch')
        _,_,body_key,streams=index.entries[oid][1]
        add(oid,native_record(index.payloads,body_key,s.inflate(body)))
        del body
        revision6=repository_metadata.revision(saved[0])=='6'
        for name,key in streams.items():
            packed=index.payloads[key]
            add(name,native_record(index.payloads,key,s.inflate(packed)))
            if revision6:
                check_packed_stream(name,records[oid]['externals'][name],key)
                packed_streams[name]=cf_records.RecordUpdate(len(packed),digest(packed),
                                                               lambda key=key:index.payloads[key])

    for name,value in initial_service(root,records,platform).items():
        add(name,value)
    validate_image(image,root,records)
    return image,packed_streams


def check_packed_stream(name,version,actual):
    if version!=actual:raise ValueError('Cache packed stream SHA-1 differs from repository version: '+name)


def initial_service(root, records, platform):
    profiles=json.loads(Path(__file__).with_name('cf_service_profiles.json').read_text(encoding='utf-8'))
    profile=profiles.get(platform_profiles.profile(platform))
    if profile is None:raise ValueError('No initial CF service profile for this platform; supply seed_cf')

    def native(value):
        return [native(item) for item in value] if isinstance(value,list) else s.atom(value)

    service={'root':('\ufeff{'+str(profile['root_format'])+','+root+',}').encode('utf-8'),
             'version':s.text_bytes([native(profile['version'])])}
    service['versions']=service_versions(service,records)
    return service


class VerifiedImage(Mapping):
    def __init__(self, checksums, read):
        self.checksums = checksums
        self.read = read

    def __getitem__(self, name):
        return self.record(name)[1]

    def record(self, name):
        expected = self.checksums[name]
        packed, raw = self.read(name)
        if digest(raw) != expected:raise ValueError('Cache entry checksum mismatch: '+name)
        return packed, raw

    def __contains__(self, name):return name in self.checksums
    def __iter__(self):return iter(self.checksums)
    def __len__(self):return len(self.checksums)


class CachedVersionIndex(external_data.VersionIndex):
    """Source frames backed by one verified open CF and its current graph."""
    def __init__(self,image,objects,records):
        self.payloads=self
        self.image=image
        self.objects=objects
        self.entries={oid:(position,(oid,(oid,),oid,{name:name for name in records[oid]['externals']}))
                      for position,oid in enumerate(objects)}

    def __getitem__(self,key):
        if isinstance(key,tuple):
            oid,=key
            return s.text_bytes(self.objects[oid])
        return self.image.record(key)[0]


@dataclass(frozen=True)
class DeltaSource:
    """Local to one operation. Only a store with a freshness check can reuse it."""
    state: dict
    service: dict
    path: Path
    tokens: dict = None
    check: Callable = None


class Cache:
    def __init__(self, directory, *, auto_remove_previous_cf=False, track_xml=False):
        self.directory = Path(directory).resolve()
        self.auto_remove_previous_cf = auto_remove_previous_cf is True
        self.track_xml = track_xml

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        from crs_tools.runtime.operation_lock import writer
        with writer(self.directory/'write.lock', 'Cache update is already running; inspect write.lock after a crashed process'):
            yield

    def index_checksum(self, generation):
        path = self.directory/'current.json'
        if not path.is_file():
            return None
        pointer = json.loads(path.read_bytes())
        if pointer['generation'] != generation:
            raise ValueError('Native cache generation changed')
        return pointer['state_sha256']

    def load_index(self, *, keyed=False):
        """Check the published index alone. No CF bytes are trusted by this read."""
        if not (self.directory/'current.json').is_file():raise ValueError('Initialize the repository cache first')
        pointer=json.loads((self.directory/'current.json').read_text(encoding='utf-8'))
        generation=pointer['generation']
        if not re.fullmatch('[0-9a-f]{32}',generation):raise ValueError('Invalid cache generation')
        folder=self.directory/'generations'/generation
        raw=(folder/'repository-state.json').read_bytes()
        if digest(raw)!=pointer['state_sha256']:raise ValueError('Cache state checksum mismatch')
        sections=('objects','entries','packed_entries') if keyed else ()
        state=workspace_index.decode(folder/workspace_index.NATIVE,raw,keyed=sections)
        if state['schema']!=1 or state['generation']!=generation:raise ValueError('Cache generation mismatch')
        return state

    def selected(self, state, names):
        """Read only missing members proven by the caller's frozen generation index."""
        expected = state.get('packed_entries')
        if not names or expected is None:
            return {}
        path = self.directory/'generations'/state['generation']/'base.cf'
        if path.resolve() != path or path.is_symlink():
            raise ValueError('Unsafe indexed CF path')
        if not path.is_file():
            return {}
        result = {}
        with cf_records.open_cf_records(path, file_backed=True) as read:
            for name in sorted(names):
                packed, _ = read(name)
                if expected[name] != dict(bytes=len(packed), sha256=digest(packed)):
                    raise ValueError('Indexed CF member checksum mismatch: '+name)
                result[name] = packed
        return result

    def load_state(self, *, keyed=False, expected_binding=None):
        """Verify the published state and CF hash without decoding its image."""
        state=self.load_index(keyed=True) if keyed else self.load_index()
        if expected_binding and any(state[k] != expected_binding[k] for k in
                                    ('repository_id', 'platform', 'repository_version')):
            raise ValueError('Native cache does not match the selected repository revision')
        path=self.directory/'generations'/state['generation']/'base.cf'
        cf_budget=limits.get('cf_bytes',file_backed=True)
        if cf_budget is not None and path.stat().st_size>cf_budget:raise ValueError('Cache CF exceeds byte limit')
        if cf_digest(path)!=state['cf_sha256']:raise ValueError('Cache CF checksum mismatch')
        return state,path

    def load(self):
        state,path=self.load_state()
        image=cf_records.read_cf(path)
        if {key:digest(raw) for key,raw in image.items()}!=state['entries']:raise ValueError('Cache entry checksum mismatch')
        validate_image(image,state['root_id'],state['objects'])
        return state,image,path

    @contextmanager
    def delta_source(self):
        yield DeltaSource(*self.load_metadata())

    def load_metadata(self):
        """Use the authenticated CF/state binding without inflating application data."""
        state,path=self.load_state()
        service=cf_records.read_records(path,SERVICE,expected_names=state['entries'])
        validate_inventory(state['entries'],service,state['root_id'],state['objects'])
        return state,service,path

    @contextmanager
    def open_image(self, state, path):
        """Verify all entry hashes, then give consumers bounded access to one record at a time."""
        with cf_records.open_cf_records(path,expected_names=state['entries'],file_backed=True) as read:
            image=VerifiedImage(state['entries'],read)
            for name in image:image[name]
            validate_image(image,state['root_id'],state['objects'])
            yield image

    @contextmanager
    def open_preparation_source(self, request, objects, base_cf, generation):
        """Bind the final compiler source to the already frozen cache generation."""
        state,path=self.load_state()
        if path!=base_cf or state['generation']!=generation:
            raise ValueError('Complete preparation cache path or generation changed')
        root,records,_=_inventory(objects.items())
        expected=(identity(request),request['platform'],request['repository_version'],root,records)
        actual=(state['repository_id'],state['platform'],state['repository_version'],state['root_id'],state['objects'])
        if expected!=actual:raise ValueError('Refresh cache before preparing source snapshots')
        with self.open_image(state,path) as image:
            yield image,CachedVersionIndex(image,objects,records)

    def publish(self,image,state,*,file_backed=False,packed_streams=None,verify=None,headers=None):
        generation=uuid.uuid4().hex;folder=self.directory/'generations'/generation
        folder.mkdir(parents=True)
        path=folder/'base.cf'
        try:
            cf_records.write_cf(path,image,file_backed=file_backed,packed_members=packed_streams)
            packed=None
            if verify is not None:
                packed,service=cf_records.record_fingerprints(path)
                validate_inventory(packed,service,state['root_id'],state['objects'])
                verify()
        except Exception:
            path.unlink(missing_ok=True)
            folder.rmdir()
            raise
        entries={key:value.sha256 if isinstance(value,cf_records.RecordUpdate) else digest(value)
                 for key,value in image.items()}
        return self.publish_state(path,state,entries,packed,headers=headers)

    def publish_state(self,path,state,entries,packed=None,*,headers=None,previous=None,removed=(),temporary_cf=False):
        """Publish only after the complete immutable file has been verified."""
        folder=path.parent;generation=folder.name
        if packed is None:packed=cf_records.record_fingerprints(path)[0]
        if packed.keys()!=entries.keys():raise ValueError('Published CF entry inventory changed')
        state=dict(state,schema=1,generation=generation,cf_sha256=published_digest(path),entries=entries,packed_entries=packed)
        descriptors = descriptor_fields(headers) if headers is not None else None
        self.publish_index(state, descriptors=descriptors, previous=previous, removed=removed,
                           temporary_stamp=cf_stamp(path) if temporary_cf else None)
        return dict(base_cf=str(path),generation=generation,repository_version=state['repository_version'],repository_id=state['repository_id'],root_id=state['root_id'])

    def publish_index(self, state, *, descriptors=None, previous=None, removed=(), temporary_stamp=None):
        """Publish the authenticated generation pointer only after the index transaction."""
        generation = state['generation']
        folder = self.directory/'generations'/generation
        raw=workspace_index.store(folder/workspace_index.NATIVE,state,descriptors=descriptors,
                                  previous=previous,removed=removed)
        pointer=dict(generation=generation,state_sha256=digest(raw))
        if temporary_stamp is not None:
            pointer['temporary_cf'] = temporary_stamp
        self.write_pointer(pointer)

    def write_pointer(self, pointer):
        temporary = self.directory/('current-'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('x', encoding='utf-8') as stream:
                json.dump(pointer, stream)
            os.replace(temporary, self.directory/'current.json')
        finally:
            temporary.unlink(missing_ok=True)

    def publish_delta(self,source,state,entries,updates,removed,source_sha256,*,file_backed=False,
                      packed_streams=None,verify=None,headers=None):
        generation=uuid.uuid4().hex;folder=self.directory/'generations'/generation;folder.mkdir(parents=True)
        packed=state.get('packed_entries')
        if packed is None:packed=cf_records.record_fingerprints(source)[0]
        target=folder/'base.cf'
        try:
            result=cf_records.replace_records(source,target,updates,removed,expected_source=packed,
                                                 file_backed=file_backed,packed_updates=packed_streams)
            if cf_digest(source)!=source_sha256:raise ValueError('Source CF changed before publishing cache')
            if verify is not None:verify()
        except Exception:
            target.unlink(missing_ok=True)
            folder.rmdir()
            raise
        return self.publish_state(target,state,entries,result,headers=headers,
                                  previous=state['generation'],removed=removed)

    def initialize(self,request):
        with self.locked():
            if (self.directory/'current.json').exists():raise ValueError('Cache already initialized')
            root,records,objects=inventory(request['context']);seed=request['seed_cf'];image=cf_records.read_cf(seed)
            validate_image(image,root,records)
            packed_streams={}
            selected={name:version for oid,row in records.items() if repository_metadata.revision(objects[oid][0])=='6'
                      for name,version in row['externals'].items()}
            if selected:
                with cf_records.open_cf_records(seed,expected_names=image) as read:
                    for name,version in selected.items():
                        packed,raw=read(name)
                        if raw!=image[name]:raise ValueError('Seed CF stream changed: '+name)
                        check_packed_stream(name,version,hashlib.sha1(packed).hexdigest())
                        packed_streams[name]=packed
            state=dict(repository_id=identity(request),platform=request['platform'],root_id=root,objects=records,
                       repository_version=s.guid(request['repository_version']))
            return self.publish(image,state,packed_streams=packed_streams,headers=objects)

    def bootstrap(self,request,*,verify=None):
        """Build the first CF from verified native repository data, without XML."""
        with self.locked():
            if (self.directory/'current.json').exists():raise ValueError('Cache already initialized')
            version=s.guid(request['repository_version'])
            if request['repository_version_after']!=version:raise ValueError('Repository changed during initial download')
            root,records,objects=inventory(request['context'],compact=True)
            index=external_data.version_index(serialization_context.storage(request,'Oversized initial repository data'))
            image,packed_streams=version_image(index,root,records,objects,request['platform'])
            state=dict(repository_id=identity(request),platform=request['platform'],root_id=root,objects=records,repository_version=version)
            from crs_tools.changes.native_history import preview_numbers
            number = preview_numbers(state).get(version)
            if number is not None:
                state['repository_number'] = number
            return self.publish(image,state,file_backed=isinstance(index.payloads,FileStorage),packed_streams=packed_streams,headers=objects,verify=verify)

    def plan(self,request):
        state,_,path=self.load_metadata();context=metadata_context.context_bytes(request['context'])
        root,records,_=inventory(context,compact=True)
        return self._plan(request,state,path,root,records,digest(context))

    @staticmethod
    def _plan(request,state,path,root,records,context_sha256):
        if (identity(request),request['platform'],root)!=(state['repository_id'],state['platform'],state['root_id']):raise ValueError('Cache belongs to another repository, platform or root')
        old=state['objects'];new=set(records)-set(old);removed=sorted(set(old)-set(records))
        bodies=sorted(oid for oid,row in records.items() if oid in new or old[oid]['local']!=row['local'])
        streams={}
        for oid,row in records.items():
            if oid in old and (row['class_id'],row['parent_id'])!=(old[oid]['class_id'],old[oid]['parent_id']):raise ValueError('Existing cache object changed class or parent')
            changed=[dict(name=name,version=repository_metadata.wire_version(version))
                     for name,version in row['externals'].items() if old.get(oid,{}).get('externals',{}).get(name)!=version]
            if changed:streams[oid]=changed
        wanted=set(records)|{name for row in records.values() for name in row['externals']}|SERVICE
        return dict(generation=state['generation'],context_sha256=context_sha256,
                    body_ids=bodies,new_ids=sorted(new),removed_ids=removed,removed_entries=sorted(set(state['entries'])-wanted),
                    fetch=[dict(object_id=oid,streams=streams.get(oid,[])) for oid in sorted(set(bodies)|set(streams))],
                    repository_version=s.guid(request['repository_version']),base_cf=str(path))

    def update(self,request,*,native_snapshots=None,reused=None,verify=None,delta=None,plan_only=False,target_number=None,
               basis=None):
        with self.locked():
            if basis is None:
                state,service,path=self.load_metadata()
            else:
                state,service,path=basis.state,basis.service.copy(),basis.path
            if delta is None:
                context=metadata_context.context_bytes(request['context'])
                root,records,objects=inventory(context,compact=True)
                plan=self._plan(request,state,path,root,records,digest(context))
            else:
                plan,root,records,objects=self.plan_delta(request,state,path,*delta)
            if request['generation']!=plan['generation']:raise ValueError('Cache changed after planning')
            if request['context_sha256']!=plan['context_sha256']:raise ValueError('Repository context changed after planning')
            if request['repository_version_after']!=plan['repository_version']:raise ValueError('Repository changed during cache update')
            file_backed=native_snapshots is not None
            if file_backed and 'snapshots' in request:raise ValueError('Ambiguous cache snapshot input')
            reused = {} if reused is None else reused
            if reused and not file_backed:raise ValueError('Cross-cache streams require file-backed snapshots')
            planned_streams = {item['name']: item['version'] for row in plan['fetch'] for item in row['streams']}
            if reused.keys()-planned_streams.keys():raise ValueError('Cross-cache streams are outside the target update')
            fetch = delta_fetch(plan, reused)
            expected={row['object_id'] for row in fetch}
            snapshots=native_snapshots if file_backed else request.get('snapshots',{})
            if set(snapshots)!=expected:raise ValueError('Cache update requires exactly the planned snapshots')
            if file_backed:
                groups={}
                for oid,index in snapshots.items():
                    if not isinstance(index,external_data.VersionIndex) or not isinstance(index.payloads,FileStorage):
                        raise ValueError('Cache update requires file-backed snapshot indexes')
                    groups.setdefault(index,set()).add(oid)
                if any(index.entries.keys()!=ids for index,ids in groups.items()):
                    raise ValueError('Cache snapshot object differs from plan')
            changed={};packed_streams={};body_ids=set(plan['body_ids'])
            for name,(packed,decoded) in reused.items():
                check_packed_stream(name,planned_streams[name],hashlib.sha1(packed.load(name)).hexdigest())
                changed[name]=decoded
                packed_streams[name]=packed

            def replacement(payloads,key,raw):
                return native_record(payloads,key,raw) if file_backed else raw

            for row in fetch:
                oid=row['object_id'];source=snapshots[oid]
                if file_backed:
                    index=source
                else:
                    raw=s.decode_storage(source,'Oversized cache snapshot input')
                    s.validate_storage(raw)
                    index=external_data.VersionIndex(raw)
                    if index.entries.keys()!={oid}:raise ValueError('Cache snapshot object differs from plan')
                _,saved,body,_=next(external_data.iter_native(index,{oid},partial_externals=True,
                                                               stream_filter=lambda *_:False))
                if len(saved)!=3:raise ValueError('Cache snapshot has invalid metadata documents')
                serialization_context.validate_metadata(saved[0],objects[oid][0],oid)
                _,_,body_key,streams=index.entries[oid][1]
                wanted={item['name']:item['version'] for item in row['streams']}
                if streams.keys()!=wanted.keys():raise ValueError('Server returned missing or unrequested cache streams')
                body=s.inflate(body)
                if oid in body_ids:changed[oid]=replacement(index.payloads,body_key,body)
                elif digest(body)!=state['entries'][oid]:raise ValueError('Body changed without a changed repository version')
                del body
                revision6=repository_metadata.revision(saved[0])=='6'
                for name,key in streams.items():
                    packed=index.payloads[key]
                    changed[name]=replacement(index.payloads,key,s.inflate(packed))
                    if revision6:
                        check_packed_stream(name,wanted[name],key)
                        packed_streams[name]=(cf_records.RecordUpdate(len(packed),digest(packed),
                            lambda payloads=index.payloads,key=key:payloads[key]) if file_backed else packed)
            entries={name:value for name,value in state['entries'].items() if name not in plan['removed_entries']}
            if packed_streams:
                budget=limits.get('image_bytes',cf_records.MAX_IMAGE_BYTES,file_backed=file_backed)
                if budget is not None and sum(value.size if file_backed else len(value) for value in changed.values())>budget:
                    raise ValueError('Oversized CF replacements')
            entries.update({name:value.sha256 if file_backed else digest(value) for name,value in changed.items()})
            updates={name:value for name,value in changed.items() if name not in packed_streams}
            # Keep all payload records supplied by the server; only service
            # versions are assembled here, without metadata property writers.
            rebuilt = bool(changed or plan['removed_entries'])
            if rebuilt:
                updates['versions'] = advance_versions(service, records, entries,
                                                       previous=basis.tokens if basis else None)
            # An empty repository revision can carry exactly the already checked table.
            if rebuilt or basis is None or records != state['objects']:
                validate_inventory(entries,service,root,records)
            if plan_only:
                if verify is not None:verify()
                if basis:
                    basis.check()
                return dict(plan_only=True, generation=state['generation'],
                            repository_version=plan['repository_version'], repository_id=state['repository_id'],
                            root_id=root, fetched_ids=sorted(expected), changed_body_ids=plan['body_ids'],
                            removed_ids=plan['removed_ids'], fetched_streams=sorted(changed.keys()-records.keys()-reused.keys()),
                            changed_sha256={name:entries[name] for name in sorted(changed)}, record_count=len(entries))
            if not changed and not plan['removed_entries'] and state['objects']==records and state['repository_version']==plan['repository_version']:
                result=dict(base_cf=str(path),generation=state['generation'],repository_version=state['repository_version'])
            else:
                expected_source=state.get('cf_sha256');state=dict(state,objects=records,repository_version=plan['repository_version'])
                state.pop('repository_number', None)
                if target_number is not None:
                    state['repository_number'] = target_number
                result=self.publish_delta(basis or path,state,entries,updates,plan['removed_entries'],expected_source,
                                          file_backed=file_backed,packed_streams=packed_streams,verify=verify,headers=objects)
            return dict(result,repository_id=state['repository_id'],root_id=state['root_id'],fetched_ids=sorted(expected),changed_body_ids=plan['body_ids'],removed_ids=plan['removed_ids'],
                        fetched_streams=sorted(name for name in changed if name not in records and name not in reused))

    def plan_delta(self,request,state,path,changed,removed):
        if state['repository_version']!=request['base_version']:
            raise ValueError('Cache revision changed after reading updateInfo')
        stamp=hashlib.sha256()
        for oid in sorted(changed):
            stamp.update(s.text_bytes(changed[oid]))
        for oid in sorted(removed):
            stamp.update(oid.encode('ascii'))
        # Compact only the per-operation copy, keeping the source proof available for rechecking.
        headers=((oid,[list(docs[0]),*docs[1:]]) for oid,docs in changed.items())
        root,records,objects=_inventory(headers,compact=True,base=state['objects'],removed=set(removed))
        return self._plan(request,state,path,root,records,stamp.hexdigest()),root,records,objects

    def source(self,request):
        """Build the source snapshots/storage locally; never request a full version."""
        state, path = self.load_state()
        root, records, objects = inventory(request['context'])
        context_key = (identity(request), request['platform'], request['repository_version'], root, records)
        cache_key = (state['repository_id'], state['platform'], state['repository_version'], state['root_id'], state['objects'])
        if context_key != cache_key:
            raise ValueError('Refresh cache before preparing source snapshots')
        wanted = set(request['snapshot_ids'])
        if len(wanted) != len(request['snapshot_ids']) or not wanted <= objects.keys():
            raise ValueError('Invalid cached snapshot selection')
        manifest = [s.atom(0), s.atom(len(objects))]
        snapshots = []
        file_backed=bool(request.get('storage_output')) and not wanted

        def payloads():
            with cf_records.open_cf_records(path,expected_names=state['entries'],file_backed=file_backed) as read:
                def verified(name):
                    packed, raw = read(name)
                    if digest(raw) != state['entries'][name]:
                        raise ValueError('Cache entry checksum mismatch: '+name)
                    return packed, raw

                service = {name: verified(name)[1] for name in SERVICE}
                validate_inventory(state['entries'], service, root, records)
                for oid, docs in objects.items():
                    metadata = s.text_bytes(docs)
                    body = verified(oid)[0]
                    yield metadata
                    yield body
                    row = records[oid]
                    streams = row['externals']
                    header = [s.atom(oid), s.atom(hashlib.sha1(metadata).hexdigest(), True),
                              s.atom(hashlib.sha1(body).hexdigest(), True)]
                    manifest.extend(header + [s.atom(len(streams))])
                    if oid in wanted:
                        snapshot_manifest = s.text_bytes([[s.atom(0), s.atom(1)] + header + [s.atom(0)]])
                        snapshot = s.storage([metadata, body], snapshot_manifest)
                        original,local=(repository_metadata.version_bytes(docs[0],slot) for slot in (7,8))
                        snapshots.append(dict(object_id=oid, snapshot=base64.b64encode(snapshot).decode(),
                            description=packet_builder.description(docs[0], original, local),
                            version_number=int(s.val(docs[0][5])), self_version_number=int(s.val(docs[0][6]))))
                        del snapshot
                    del metadata, body
                    for name in streams:
                        packed = verified(name)[0]
                        manifest.extend([s.atom(name, True), s.atom(hashlib.sha1(packed).hexdigest(), True)])
                        yield packed
                        del packed

        if request.get('storage_output'):
            with closing(payloads()) as records_iter:
                result=write_storage(request['storage_output'],records_iter,lambda:s.text_bytes([manifest]),file_backed=file_backed)
            return dict(result,snapshots=snapshots,repository_version=state['repository_version'])
        values=list(payloads());storage=s.storage(values,s.text_bytes([manifest]))
        if len(storage)>limits.get('storage_bytes',external_data.MAX_STORAGE_BYTES):raise ValueError('Cached version storage exceeds resource limit')
        return dict(snapshots=snapshots,storage=base64.b64encode(storage).decode(),repository_version=state['repository_version'])


def preparation_state(directory):
    """Return one fully verified cache generation for a preparation journal."""
    return Cache(directory).load()[0]


def repository_binding(repository):
    return dict(repository_version=repository.session.version(), repository_id=repository.repository_id(),
                platform=repository.session.platform)


def delta_fetch(plan, reused):
    bodies = set(plan['body_ids'])
    result = []
    for row in plan['fetch']:
        streams = [item for item in row['streams'] if item['name'] not in reused]
        if streams or row['object_id'] in bodies:
            result.append(dict(object_id=row['object_id'], streams=streams))
    return result


def stream_reuse(records, source, image, selected):
    reused = {}
    candidates = 0
    for oid, row in records.items():
        previous = source['objects'].get(oid)
        if previous is None or any(previous[key] != row[key] for key in ('class_id', 'parent_id')):
            continue
        for name, token in row['externals'].items():
            old = previous['externals'].get(name)
            if name not in selected or old is None:
                continue
            if not repository_metadata.PACKED_VERSION.fullmatch(token):
                candidates += old == token
                continue
            read = partial(image.record, name)
            packed, decoded = read()
            if hashlib.sha1(packed).hexdigest() == token:
                reused[name] = (
                    cf_records.RecordUpdate(len(packed), digest(packed), lambda read=read: read()[0]),
                    cf_records.RecordUpdate(len(decoded), digest(decoded), lambda read=read: read()[1]),
                )
    return reused, candidates


def descriptor_fields(objects):
    """Keep the five wire fields missing from the version and ownership index."""
    for oid, docs in objects.items():
        m = docs[0]
        yield oid, dict(name=s.val(m[9]), pos=int(s.val(m[10])), owner_id=s.val(m[4]),
                        version=int(s.val(m[5])), own_version=int(s.val(m[6])))


def addressed_descriptions(objects, ids):
    descriptions = {}
    for oid in ids:
        header, = objects[oid]
        row = packet_builder.describe_header(header)
        row.update(version=int(s.val(header[5])), own_version=int(s.val(header[6])), deleted=False)
        descriptions[oid] = row
    return descriptions


def refresh_delta(repository, directory, *, plan_only=False, binding=None):
    """Advance the existing cache using the target repository's own delta."""
    return advance_delta(repository, Cache(directory), plan_only=plan_only, binding=binding)


def read_delta(repository, prior, binding):
    """Require a forward transition in the same history before reading updateInfo."""
    from crs_tools.changes.native_history import History, preview_numbers

    base, version = prior['repository_version'], binding['repository_version']
    base_number = prior.get('repository_number')
    if base_number is not None and (type(base_number) is not int or base_number <= 0):
        raise ValueError('Invalid cache revision number')
    numbers = preview_numbers(binding)
    if base not in numbers:
        history = History(repository.session,repository.work).versions(include_file=False, since=base_number)
        numbers = {row['id']:row['number'] for row in history}
        if len(numbers)!=len(history) or len(set(numbers.values()))!=len(history):
            raise ValueError('Ambiguous cache revision history')
    if (base not in numbers or version not in numbers or numbers[base]>=numbers[version]
            or numbers[base] <= 0 or numbers[version] != max(numbers.values())
            or (base_number is not None and numbers[base] != base_number)):
        raise ValueError('Cache base revision is not an earlier version in the target history')
    changed,removed,metadata_bytes=repository.context_delta(base,version,numbers[version])
    return changed,removed,dict(base_number=numbers[base],target_number=numbers[version],
                                delta_metadata_bytes=metadata_bytes,delta_descriptors=len(changed))


def advance_delta(repository, cache, *, plan_only=False, binding=None):
    with cache.delta_source() as basis:
        return _advance_delta(repository, cache, basis, plan_only, binding)


def _advance_delta(repository, cache, basis, plan_only, binding):
    state,path=basis.state,basis.path
    if binding is None:
        binding=repository_binding(repository)
    if (binding['repository_id'],binding['platform'])!=(state['repository_id'],state['platform']):
        raise ValueError('Cache belongs to another repository or platform')
    base=state['repository_version']
    version=binding['repository_version']
    if base==version:
        repository.check_version(version)
        if basis.check:
            basis.check()
        return dict(binding,base_version=base,base_cf=str(path),generation=state['generation'],
                    plan_only=plan_only,fetched_ids=[],fetched_streams=[],removed_ids=[],delta_metadata_bytes=0)
    changed,removed,details=read_delta(repository,state,binding)
    request=dict(binding,base_version=base,repository_version_after=version)
    plan,_,_,objects=cache.plan_delta(request,state,path,changed,removed)
    request.update(generation=plan['generation'],context_sha256=plan['context_sha256'])
    with TemporaryDirectory(prefix='cf-metadata-delta-',dir=repository.work) as temporary:
        fetch=plan['fetch']
        descriptions=addressed_descriptions(objects,(row['object_id'] for row in fetch))
        snapshots=repository.cache_snapshots(descriptions,version,fetch,Path(temporary))
        repository.check_version(version)
        result=cache.update(request,native_snapshots=snapshots,delta=(changed,removed),
                            plan_only=plan_only,verify=lambda:repository.check_version(version),
                            target_number=details['target_number'],basis=basis if basis.check else None)
    return dict(result,base_version=base,**details)


def addressed_cf(repository, version, records, objects, reused, service, directory):
    fetch = [dict(object_id=oid, streams=[
        dict(name=name, version=repository_metadata.wire_version(token))
        for name, token in row['externals'].items() if name not in reused
    ]) for oid, row in records.items()]
    snapshots = repository.cache_snapshots(addressed_descriptions(objects, records), version, fetch, directory)
    if snapshots.keys() != records.keys():
        raise ValueError('Refreshed CF bodies differ from the target inventory')

    image = dict(service)
    packed_streams = {}
    for name, (packed, decoded) in reused.items():
        packed_streams[name] = packed
        image[name] = decoded
    fetched_bytes = 0
    for oid, index in snapshots.items():
        _, (_, meta, body, streams) = index.entries[oid]
        header = repository_metadata.documents(index.payloads[meta], oid)[0]
        serialization_context.validate_metadata(header, objects[oid][0], oid)
        expected = records[oid]['externals']
        if streams.keys() != expected.keys() - reused.keys():
            raise ValueError('Refreshed CF streams differ from the requested target streams')
        image[oid] = native_record(index.payloads, body, s.inflate(index.payloads[body]))
        for name, key in streams.items():
            packed = index.payloads[key]
            image[name] = native_record(index.payloads, key, s.inflate(packed))
            fetched_bytes += len(packed)
            if repository_metadata.revision(header) == '6':
                check_packed_stream(name, expected[name], hashlib.sha1(packed).hexdigest())
                packed_streams[name] = cf_records.RecordUpdate(
                    len(packed), digest(packed), partial(index.payloads.__getitem__, key))
    return image, packed_streams, fetched_bytes


def refresh_from_cache(repository, directory, source_directory, *, plan_only=False):
    """Refresh an independent main configuration cache with verified streams."""
    cache, source_cache = Cache(directory), Cache(source_directory)
    if source_cache.directory == cache.directory:
        raise ValueError('Source and target cache directories must differ')
    source, _, path = source_cache.load_metadata()
    binding = repository_binding(repository)
    version = binding['repository_version']
    if binding['platform'] != source['platform']:
        raise ValueError('Source and target cache platforms differ')
    context = metadata_context.context_bytes(repository.context_graph(version))
    root, records, objects = inventory(context, compact=True)
    if root != source['root_id'] or records[root]['class_id'] != metadata_identifiers.class_id('Configuration'):
        raise ValueError('Source and target must share the main configuration root')
    revisions = {}
    for docs in objects.values():
        revision = repository_metadata.revision(docs[0])
        revisions[revision] = revisions.get(revision, 0) + 1
    plan = None
    if (cache.directory / 'current.json').exists():
        target, _, target_path = cache.load_metadata()
        plan = Cache._plan(binding, target, target_path, root, records, digest(context))
        target_bodies = len(plan['body_ids'])
        selected = {item['name'] for row in plan['fetch'] for item in row['streams']}
    else:
        target_bodies = len(records)
        selected = {name for row in records.values() for name in row['externals']}
    with cf_records.open_cf_records(path, expected_names=source['entries'], file_backed=True) as read:
        reused, candidates = stream_reuse(records, source, VerifiedImage(source['entries'], read), selected)
        result = dict(binding, root_id=root, source_generation=source['generation'],
                      source_repository_id=source['repository_id'],
                      source_repository_version=source['repository_version'], metadata_revisions=revisions,
                      revision5_stream_candidates=candidates, reused_streams=len(reused),
                      reused_stream_bytes=sum(packed.size for packed, _ in reused.values()),
                      target_bodies=target_bodies, target_streams_to_fetch=len(selected)-len(reused))
        if plan_only:
            repository.check_version(version)
            return dict(result, plan_only=True)
        if plan is not None:
            fetch = delta_fetch(plan, reused)
            ids = {row['object_id'] for row in fetch}
            with TemporaryDirectory(prefix='cf-cache-refresh-', dir=repository.work) as temporary:
                snapshots = repository.cache_snapshots(addressed_descriptions(objects, ids), version,
                                                       fetch, Path(temporary))
                fetched_bytes = sum(len(index.payloads[key]) for oid,index in snapshots.items()
                                    for key in index.entries[oid][1][3].values())
                repository.check_version(version)
                request = dict(binding, context=context, generation=plan['generation'],
                               context_sha256=plan['context_sha256'], repository_version_after=version)
                published = cache.update(request, native_snapshots=snapshots, reused=reused,
                                         verify=lambda: repository.check_version(version))
            return dict(result, **published, fetched_stream_bytes=fetched_bytes)
        if not reused:
            raise ValueError('Target has no SHA-1 verified streams to reuse')
        with cache.locked(), TemporaryDirectory(prefix='cf-cache-refresh-', dir=repository.work) as temporary:
            if (cache.directory / 'current.json').exists():
                raise ValueError('Target cache already initialized')
            service = initial_service(root, records, binding['platform'])
            image, packed, fetched_bytes = addressed_cf(
                repository, version, records, objects, reused, service, Path(temporary))
            validate_inventory(image, service, root, records)
            state = dict(binding, root_id=root, objects=records)
            published = cache.publish(image, state, file_backed=True, packed_streams=packed, headers=objects,
                                      verify=lambda: repository.check_version(version))
    return dict(result, **published, fetched_stream_bytes=fetched_bytes)


def refresh(repository, directory, *, binding=None, seed_cf=None):
    """Refresh a pinned CF generation using addressable, disk-backed snapshots."""
    cache = Cache(directory)
    binding = repository_binding(repository) if binding is None else binding
    version = binding['repository_version']
    request = dict(binding, context=repository.context_graph(version))
    if seed_cf is not None:
        state = cache.initialize(dict(request, seed_cf=seed_cf))
    elif not (cache.directory / 'current.json').exists():
        storage = repository.version_storage(version)
        try:
            state = cache.bootstrap(dict(request, storage_file=str(storage), repository_version_after=version))
        finally:
            storage.unlink(missing_ok=True)
    else:
        plan = cache.plan(request)
        descriptions = repository.descriptions({row['object_id'] for row in plan['fetch']})
        with TemporaryDirectory(prefix='cache-refresh-', dir=repository.work) as temporary:
            snapshots = repository.cache_snapshots(descriptions, version, plan['fetch'], Path(temporary))
            repository.check_version(version)
            state = cache.update(dict(request, generation=plan['generation'], context_sha256=plan['context_sha256'],
                                      repository_version_after=version), native_snapshots=snapshots)
    return cache, state, request


def run(request):
    cache=Cache(request['cache_directory'])
    if request['mode']=='initialize':return cache.initialize(request)
    if request['mode']=='bootstrap':return cache.bootstrap(request)
    if request['mode']=='plan':return cache.plan(request)
    if request['mode']=='update':return cache.update(request)
    if request['mode']=='source':return cache.source(request)
    raise ValueError('Unknown repository cache mode')
