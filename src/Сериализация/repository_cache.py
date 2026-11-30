"""Incremental native CF cache. Never compile XML or modify a repository here."""
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import uuid
from xml.etree import ElementTree as E

import external_data
import ibcmd_backend
import metadata_context
import native_metadata as s
import packet_builder
import serialization_context
import platform_profiles
import native_streams
import resource_limits as limits
from native_storage_file import write as write_storage

SERVICE={'root','version','versions'}


def service_versions(image,records):
    values={oid:row['local'] for oid,row in records.items()}
    for row in records.values():values.update(row['externals'])
    for key in ('root','version'):values[key]=str(uuid.uuid5(uuid.NAMESPACE_OID,key+':'+digest(image[key])))
    anchor=digest(json.dumps(values,sort_keys=True).encode())
    values['versions']=str(uuid.uuid5(uuid.NAMESPACE_OID,'versions:'+anchor))
    values['']=str(uuid.uuid5(uuid.NAMESPACE_OID,'header:'+anchor))
    atoms=[s.atom(1),s.atom(len(values))]
    for key in sorted(values):atoms.extend([s.atom(key,True),s.atom(values[key])])
    return s.text_bytes([atoms])


def digest(raw):return hashlib.sha256(raw).hexdigest()


def inventory(context,*,compact=False):
    objects={};roots=[];records={};names=set();identities={}
    for oid,docs in metadata_context.iter_context_objects(context):
        m=docs[0]
        if s.val(m[3])==s.ZERO:roots.append(oid)
        for value in native_streams.identities(docs[0]):
            if value in identities:raise ValueError('Ambiguous cache stream owner identity')
            identities[value]=oid
        streams=serialization_context.external_versions(m[11])
        if native_streams.select(m,streams)!=set(streams) or names.intersection(streams):raise ValueError('Invalid cache stream ownership')
        if oid in names:raise ValueError('Duplicate cache entry')
        names.update(streams);names.add(oid)
        records[oid]=dict(local=metadata_context.guid(s.val(m[8])),original=metadata_context.guid(s.val(m[7])),
                          class_id=s.val(m[2]),parent_id=s.val(m[3]),externals=streams)
        if compact:
            # Bootstrap compares precisely fields 0..11 against the complete
            # version; remaining documents/maps are not used by that operation.
            # Shape and stream-owner maps were validated before discarding them.
            m[12:]=[None]*5
            objects[oid]=[m]
        else:objects[oid]=docs
    if len(roots)!=1:raise ValueError('Cache requires exactly one configuration root')
    return roots[0],records,objects


def versions(raw):
    docs=s.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1:raise ValueError('Invalid CF versions documents')
    row=docs[0]
    if len(row)<4 or s.val(row[0])!='1' or len(row)!=2+2*int(s.val(row[1])):raise ValueError('Invalid CF versions layout')
    result={}
    for i in range(2,len(row),2):
        name=s.val(row[i])
        if name in result or not row[i].quoted:raise ValueError('Duplicate/invalid CF version entry')
        result[name]=metadata_context.guid(s.val(row[i+1]))
    if '' not in result:raise ValueError('Missing CF versions header')
    return result


def validate_image(image,root,records):
    return validate_inventory(image,image,root,records)


def validate_inventory(names,service,root,records):
    """Check member names and service metadata without reading application data."""
    expected={oid:row['local'] for oid,row in records.items()}
    for row in records.values():expected.update(row['externals'])
    if set(names)!=set(expected)|SERVICE:raise ValueError('CF inventory differs from repository context')
    v=versions(service['versions'])
    if set(v)!=set(names)|{''} or any(v.get(key)!=value for key,value in expected.items()):raise ValueError('CF versions differ from repository context')
    root_doc=s.Parser(service['root'].decode('utf-8-sig')).documents()
    if len(root_doc)!=1 or len(root_doc[0])!=2 or s.val(root_doc[0][0])!='2' or s.val(root_doc[0][1])!=root:
        raise ValueError('CF root differs from repository context')


def identity(request):
    if 'repository_info' in request:
        text=request['repository_info']
        if len(text)>s.MAX_BYTES or '<!DOCTYPE' in text.upper():raise ValueError('Invalid repository information')
        root=E.fromstring(text);q='{'+s.NS+'}'
        for node in root.iter():
            if node.tag in (q+'exc',q+'exception') and (node.text or '').strip():raise ValueError('Repository information failed')
        node=root.find(q+'info/'+q+'info/'+q+'depotID')
        if node is None:raise ValueError('Missing repository identity')
        return metadata_context.guid(node.get('value'))
    return metadata_context.guid(request['repository_id'])


class Cache:
    def __init__(self,directory):self.directory=Path(directory).resolve()

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        lock=self.directory/'write.lock'
        try:fd=os.open(str(lock),os.O_WRONLY|os.O_CREAT|os.O_EXCL)
        except FileExistsError:raise ValueError('Cache update is already running; inspect write.lock after a crashed process') from None
        try:
            os.write(fd,str(os.getpid()).encode());os.close(fd)
            yield
        finally:lock.unlink()

    def load_state(self):
        """Verify the published state and CF hash without decoding its image."""
        if not (self.directory/'current.json').is_file():raise ValueError('Initialize the repository cache first')
        pointer=json.loads((self.directory/'current.json').read_text(encoding='utf-8'))
        generation=pointer['generation']
        if not re.fullmatch('[0-9a-f]{32}',generation):raise ValueError('Invalid cache generation')
        folder=self.directory/'generations'/generation
        raw=(folder/'repository-state.json').read_bytes()
        if digest(raw)!=pointer['state_sha256']:raise ValueError('Cache state checksum mismatch')
        state=json.loads(raw)
        path=folder/'base.cf'
        if path.stat().st_size>limits.get('cf_bytes',ibcmd_backend.MAX_CF_BYTES):raise ValueError('Cache CF exceeds byte limit')
        if state['schema']!=1 or state['generation']!=generation or limits.file_digest(path)!=state['cf_sha256']:raise ValueError('Cache CF checksum mismatch')
        return state,path

    def load(self):
        state,path=self.load_state()
        image=ibcmd_backend.read_cf(path)
        if {key:digest(raw) for key,raw in image.items()}!=state['entries']:raise ValueError('Cache entry checksum mismatch')
        validate_image(image,state['root_id'],state['objects'])
        return state,image,path

    def load_metadata(self):
        """Use the authenticated CF/state binding without inflating application data."""
        state,path=self.load_state()
        service=ibcmd_backend.read_records(path,SERVICE,expected_names=state['entries'])
        validate_inventory(state['entries'],service,state['root_id'],state['objects'])
        return state,service,path

    def publish(self,image,state):
        generation=uuid.uuid4().hex;folder=self.directory/'generations'/generation
        folder.mkdir(parents=True)
        path=folder/'base.cf';ibcmd_backend.write_cf(path,image)
        return self.publish_state(path,state,{key:digest(raw) for key,raw in image.items()})

    def publish_state(self,path,state,entries,packed=None):
        """Publish only after the complete immutable file has been verified."""
        folder=path.parent;generation=folder.name
        if packed is None:packed=ibcmd_backend.record_fingerprints(path)[0]
        if packed.keys()!=entries.keys():raise ValueError('Published CF entry inventory changed')
        state=dict(state,schema=1,generation=generation,cf_sha256=limits.file_digest(path),entries=entries,packed_entries=packed)
        raw=(json.dumps(state,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf-8')
        (folder/'repository-state.json').write_bytes(raw)
        pointer=dict(generation=generation,state_sha256=digest(raw))
        temporary=self.directory/('current-'+generation+'.tmp')
        temporary.write_text(json.dumps(pointer),encoding='utf-8')
        os.replace(str(temporary),str(self.directory/'current.json'))
        return dict(base_cf=str(path),generation=generation,repository_version=state['repository_version'],repository_id=state['repository_id'],root_id=state['root_id'])

    def publish_delta(self,source,state,entries,updates,removed,source_sha256):
        generation=uuid.uuid4().hex;folder=self.directory/'generations'/generation;folder.mkdir(parents=True)
        packed=state.get('packed_entries')
        if packed is None:packed=ibcmd_backend.record_fingerprints(source)[0]
        target=folder/'base.cf'
        result=ibcmd_backend.replace_records(source,target,updates,removed,expected_source=packed)
        if limits.file_digest(source)!=source_sha256:raise ValueError('Source CF changed before publishing cache')
        return self.publish_state(target,state,entries,result)

    def initialize(self,request):
        with self.locked():
            if (self.directory/'current.json').exists():raise ValueError('Cache already initialized')
            root,records,_=inventory(request['context']);image=ibcmd_backend.read_cf(request['seed_cf'])
            validate_image(image,root,records)
            state=dict(repository_id=identity(request),platform=request['platform'],root_id=root,objects=records,
                       repository_version=metadata_context.guid(request['repository_version']))
            return self.publish(image,state)

    def bootstrap(self,request):
        """Build the first CF from verified native repository data, without XML."""
        with self.locked():
            if (self.directory/'current.json').exists():raise ValueError('Cache already initialized')
            version=metadata_context.guid(request['repository_version'])
            if request['repository_version_after']!=version:raise ValueError('Repository changed during initial download')
            root,records,objects=inventory(request['context'],compact=True)
            profiles=json.loads(Path(__file__).with_name('cf_service_profiles.json').read_text(encoding='utf-8'))
            profile=profiles.get(platform_profiles.profile(request['platform']))
            if profile is None:raise ValueError('No initial CF service profile for this platform; supply seed_cf')
            data=serialization_context.storage(request,'Oversized initial repository data')
            image={};decoded_bytes=0
            def add(name,raw):
                nonlocal decoded_bytes
                decoded_bytes+=len(raw)
                if decoded_bytes>limits.get('image_bytes',ibcmd_backend.MAX_IMAGE_BYTES):raise ValueError('Oversized decoded initial CF image')
                if name in image:raise ValueError('Duplicate initial CF member')
                image[name]=raw
            for oid,saved,body,streams in external_data.iter_native(data,set(objects)):
                m=objects[oid][0];expected=records[oid]
                serialization_context.validate_metadata(saved[0],m,oid,'Initial repository data/context mismatch')
                actual=serialization_context.external_versions(saved[0][11])
                wanted=expected['externals']
                if actual!=wanted:raise ValueError('Initial stream versions differ from context')
                add(oid,s.inflate(body))
                for name,blob in streams.items():add(name,s.inflate(blob))
            def native(value):return [native(item) for item in value] if isinstance(value,list) else s.atom(value)
            add('root',('﻿{'+str(profile['root_format'])+','+root+',}').encode('utf-8'))
            add('version',s.text_bytes([native(profile['version'])]))
            add('versions',service_versions(image,records))
            validate_image(image,root,records)
            state=dict(repository_id=identity(request),platform=request['platform'],root_id=root,objects=records,repository_version=version)
            return self.publish(image,state)

    def plan(self,request):
        state,service,path=self.load_metadata();root,records,_=inventory(request['context'],compact=True)
        if (identity(request),request['platform'],root)!=(state['repository_id'],state['platform'],state['root_id']):raise ValueError('Cache belongs to another repository, platform or root')
        old=state['objects'];new=set(records)-set(old);removed=sorted(set(old)-set(records))
        bodies=sorted(oid for oid,row in records.items() if oid in new or old[oid]['local']!=row['local'])
        streams={}
        for oid,row in records.items():
            if oid in old and (row['class_id'],row['parent_id'])!=(old[oid]['class_id'],old[oid]['parent_id']):raise ValueError('Existing cache object changed class or parent')
            changed=[dict(name=name,version=uuid.UUID(version).bytes_le.hex()+'00000000') for name,version in row['externals'].items() if old.get(oid,{}).get('externals',{}).get(name)!=version]
            if changed:streams[oid]=changed
        wanted=set(records)|{name for row in records.values() for name in row['externals']}|SERVICE
        return dict(generation=state['generation'],context_sha256=digest(metadata_context.context_bytes(request['context'])),
                    body_ids=bodies,new_ids=sorted(new),removed_ids=removed,removed_entries=sorted(set(state['entries'])-wanted),
                    fetch=[dict(object_id=oid,streams=streams.get(oid,[])) for oid in sorted(set(bodies)|set(streams))],
                    repository_version=metadata_context.guid(request['repository_version']),base_cf=str(path))

    def update(self,request):
        with self.locked():
            plan=self.plan(request)
            if request['generation']!=plan['generation']:raise ValueError('Cache changed after planning')
            if request['context_sha256']!=plan['context_sha256']:raise ValueError('Repository context changed after planning')
            if request['repository_version_after']!=plan['repository_version']:raise ValueError('Repository changed during cache update')
            state,service,path=self.load_metadata();root,records,_=inventory(request['context'],compact=True)
            expected={row['object_id'] for row in plan['fetch']};snapshots=request.get('snapshots',{})
            if set(snapshots)!=expected:raise ValueError('Cache update requires exactly the planned snapshots')
            changed={}
            for row in plan['fetch']:
                oid=row['object_id'];encoded=snapshots[oid]
                frame=serialization_context.read(dict(context=request['context'],snapshot=encoded),oid)
                result=external_data.extract_many(base64.b64decode(encoded,validate=True),{oid},partial_externals=True)[oid]
                wanted={item['name'] for item in row['streams']}
                if {item['name'] for item in result['externals']}!=wanted:raise ValueError('Server returned missing or unrequested cache streams')
                body=s.inflate(frame.data)
                if oid in plan['body_ids']:changed[oid]=body
                elif digest(body)!=state['entries'][oid]:raise ValueError('Body changed without a changed repository version')
                for item in result['externals']:
                    version=records[oid]['externals'][item['name']]
                    if item['version']!=uuid.UUID(version).bytes_le.hex()+'00000000':raise ValueError('Cache stream version mismatch')
                    changed[item['name']]=s.inflate(base64.b64decode(item['data'],validate=True))
            entries={name:value for name,value in state['entries'].items() if name not in plan['removed_entries']}
            entries.update({name:digest(raw) for name,raw in changed.items()});updates=dict(changed)
            # Keep all payload records supplied by the server; only service
            # versions are assembled here, without metadata property writers.
            previous=versions(service['versions']);values={oid:row['local'] for oid,row in records.items()}
            for row in records.values():values.update(row['externals'])
            for name in SERVICE|{''}:values[name]=previous[name]
            if changed or plan['removed_entries']:
                payload_digest=b''.join(key.encode()+b'\0'+value.encode() for key,value in sorted(entries.items()) if key!='versions')
                revision_map=json.dumps({key:value for key,value in values.items() if key not in ('','versions')},sort_keys=True).encode()
                anchor=digest(payload_digest+b'\0'+revision_map)
                values['versions']=str(uuid.uuid5(uuid.NAMESPACE_OID,anchor))
                values['']=str(uuid.uuid5(uuid.NAMESPACE_OID,'header:'+anchor))
                atoms=[s.atom(1),s.atom(len(values))]
                for key in sorted(values):atoms.extend([s.atom(key,True),s.atom(values[key])])
                updates['versions']=s.text_bytes([atoms]);service['versions']=updates['versions'];entries['versions']=digest(updates['versions'])
            validate_inventory(entries,service,root,records)
            if not changed and not plan['removed_entries'] and state['objects']==records and state['repository_version']==plan['repository_version']:
                result=dict(base_cf=str(path),generation=state['generation'],repository_version=state['repository_version'])
            else:
                expected_source=state['cf_sha256'];state=dict(state,objects=records,repository_version=plan['repository_version'])
                result=self.publish_delta(path,state,entries,updates,plan['removed_entries'],expected_source)
            return dict(result,repository_id=state['repository_id'],root_id=state['root_id'],fetched_ids=sorted(expected),changed_body_ids=plan['body_ids'],removed_ids=plan['removed_ids'],
                        fetched_streams=sorted(name for name in changed if name not in records))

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

        def payloads():
            with ibcmd_backend.open_cf_records(path, expected_names=state['entries']) as read:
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
                        original = uuid.UUID(row['original']).bytes_le + bytes(4)
                        local = uuid.UUID(row['local']).bytes_le + bytes(4)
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
                result=write_storage(request['storage_output'],records_iter,lambda:s.text_bytes([manifest]))
            return dict(result,snapshots=snapshots,repository_version=state['repository_version'])
        values=list(payloads());storage=s.storage(values,s.text_bytes([manifest]))
        if len(storage)>limits.get('storage_bytes',external_data.MAX_STORAGE_BYTES):raise ValueError('Cached version storage exceeds resource limit')
        return dict(snapshots=snapshots,storage=base64.b64encode(storage).decode(),repository_version=state['repository_version'])


def run(request):
    cache=Cache(request['cache_directory'])
    if request['mode']=='initialize':return cache.initialize(request)
    if request['mode']=='bootstrap':return cache.bootstrap(request)
    if request['mode']=='plan':return cache.plan(request)
    if request['mode']=='update':return cache.update(request)
    if request['mode']=='source':return cache.source(request)
    raise ValueError('Unknown repository cache mode')


if __name__=='__main__':
    from serializer_cli import run as cli
    cli(run)
