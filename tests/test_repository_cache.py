"""Incremental CF generations, selective streams and failed-update isolation."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
import zlib
from unittest import mock
from xml.etree import ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.cache import repository_cache as cache
from crs_tools.formats import cf_container
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as s
from crs_tools.repository import external_data
from crs_tools.repository.file_exchange import RepositoryHTTPError
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.changes.native_history import History
from crs_tools.repository.repository_objects import NS, Q, UPDATE_INFO, RepositoryObjects
from crs_tools.runtime import resource_limits

ROOT='11111111-1111-4111-8111-111111111111'
CHILD='22222222-2222-4222-8222-222222222222'
REPO='33333333-3333-4333-8333-333333333333'
OLD='44444444-4444-4444-8444-444444444444'
NEW='55555555-5555-4555-8555-555555555555'
OTHER='66666666-6666-4666-8666-666666666666'


def docs(oid,parent,version=OLD,streams=None):
    a=s.atom;streams=streams or {}
    m=[a(5),a(oid),a(metadata_identifiers.class_id('Configuration' if parent==s.ZERO else 'Catalog')),
       a(parent),a(s.ZERO),a(1),a(1),a(version),a(version),a('Object',True),a(0),
       [a(len(streams))]+[v for name,version in streams.items() for v in (a(name,True),a(version))],
       [a(0)],[a(0)],[a(0)],a('descriptor',True),a(0)]
    return [m,[a(0)],[a(0)]]


def context(objects):return base64.b64encode(s.storage([s.text_bytes(row) for row in objects.values()],s.text_bytes([[s.atom(0)]]))).decode()


def snapshot(oid,description,body,streams=None,*,packed_streams=None):
    streams=streams or {};meta=s.text_bytes(description);body=s.compress(body)
    packed_streams=packed_streams or {}
    payloads=[meta,body];a=s.atom
    manifest=[a(0),a(1),a(oid),a(hashlib.sha1(meta).hexdigest(),True),a(hashlib.sha1(body).hexdigest(),True),a(len(streams))]
    for name,raw in streams.items():
        packed=packed_streams[name] if name in packed_streams else s.compress(raw)
        payloads.append(packed);manifest.extend([a(name,True),a(hashlib.sha1(packed).hexdigest(),True)])
    return base64.b64encode(s.storage(payloads,s.text_bytes([manifest]))).decode()


def joined_snapshots(values):
    a=s.atom;payloads={};manifest=[a(0),a(len(values))]
    for item in values:
        records,entry=external_data.records(base64.b64decode(item))
        _,meta,body,streams=next(external_data.manifest_entries(records,entry))
        for name in (meta,body,*streams.values()):payloads[name]=records[name]
        manifest.extend(entry[2:])
    return base64.b64encode(s.storage(list(payloads.values()),s.text_bytes([manifest]))).decode()


def snapshot_descriptor(oid, description):
    fields = description[0]
    return dict(id=oid,class_id=s.val(fields[2]),parent_id=s.val(fields[3]),owner_id=s.val(fields[4]),
                version=int(s.val(fields[5])),own_version=int(s.val(fields[6])),name='Object',pos=0,
                original=uuid.UUID(s.val(fields[7])).bytes_le.hex()+'00000000',
                local=uuid.UUID(s.val(fields[8])).bytes_le.hex()+'00000000')


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.cache=cache.Cache(self.work/'.crs-cache')
        self.objects={ROOT:docs(ROOT,s.ZERO),CHILD:docs(CHILD,ROOT,streams={CHILD+'.0':OLD,CHILD+'.1':OLD})}
        self.image={'root':s.text_bytes([[s.atom(2),s.atom(ROOT)]]),'version':b'{1,0}',ROOT:b'root body',CHILD:b'child body',CHILD+'.0':b'first',CHILD+'.1':b'second'}
        values={key:OLD for key in self.image};values.update(versions=OLD);values['']=OLD
        self.image['versions']=s.text_bytes([[s.atom(1),s.atom(len(values))]+[v for key,value in values.items() for v in (s.atom(key,True),s.atom(value))]])
        seed=self.work/'seed.cf';cf_records.write_cf(seed,self.image)
        self.request=dict(context=context(self.objects),repository_id=REPO,platform='8.5.1.1529',repository_version=OLD,seed_cf=str(seed))
        self.initial=self.cache.initialize(self.request)

    def update(self,objects=None,snapshots=None,**extra):
        request=dict(self.request,context=context(objects or self.objects),repository_version=NEW)
        plan=self.cache.plan(request)
        request.update(generation=plan['generation'],context_sha256=plan['context_sha256'],repository_version_after=NEW,snapshots=snapshots or {})
        request.update(extra)
        return self.cache.update(request)

    def bootstrap_request(self):
        source=self.cache.source(dict(self.request,snapshot_ids=[]))
        return dict(self.request,storage=source['storage'],repository_version_after=OLD)

    def test_partial_and_full_inventory_share_the_root_identity_check(self):
        from crs_tools.exports import partial_baseline

        state, _ = self.cache.load_state()
        expected = cache.record_versions(state['objects'])
        for i, raw in enumerate((self.image['root'], f'{{2,{ROOT},QUJD\r\nRA==}}'.encode())):
            image = dict(self.image, root=raw)
            path = self.work / f'root-{i}.cf'
            cf_records.write_cf(path, image)
            self.assertEqual(cache.validate_image(image, ROOT, state['objects']), expected)
            with mock.patch.object(s, 'inflate', wraps=s.inflate) as inflate:
                self.assertEqual(partial_baseline.native_versions(path, state), expected)
                self.assertEqual(inflate.call_count, 2)
            self.assertEqual(cf_records.read_records(path, {'root'})['root'], raw)
        for i, raw in enumerate((f'{{2,{OTHER},QUJDRA==}}', f'{{2,{ROOT},invalid!}}')):
            image = dict(self.image, root=raw.encode())
            path = self.work / f'wrong-root-{i}.cf'
            cf_records.write_cf(path, image)
            with self.assertRaisesRegex(ValueError, 'CF root'):
                cache.validate_image(image, ROOT, state['objects'])
            with self.assertRaisesRegex(ValueError, 'CF root'):
                partial_baseline.native_versions(path, state)

    def test_update_info_delta_preserves_retained_cf_and_publishes_changes(self):
        stream=OTHER+'.0'
        added=docs(OTHER,ROOT,version=NEW,streams={stream:NEW})
        raw=s.text_bytes(added)
        manifest=s.text_bytes([[s.atom(0),s.atom(1),s.atom(OTHER),
                                s.atom(hashlib.sha1(raw).hexdigest(),True),s.atom('0'*40,True),s.atom(0)]])
        delta=base64.b64encode(s.storage([raw],manifest)).decode()
        frame=snapshot(OTHER,added,b'added body',{stream:b'added stream'})
        repository=RepositoryObjects(mock.Mock(platform=self.request['platform']),self.work)
        repository.session.version.return_value=NEW
        repository.repository_id=mock.Mock(return_value=REPO)
        repository.context_graph=mock.Mock(side_effect=AssertionError('Full graph requested'))

        def receive(method,write,build_params):
            self.assertEqual(method,UPDATE_INFO)
            params=ET.Element('params',{'xmlns:crs':NS})
            build_params(params)
            self.assertEqual(params[0].get('value'),OLD)
            field='<crs:verNum value="519"/>' if repository.session.receive.call_count==1 else '<crs:verNum>519</crs:verNum>'
            response=(f'<crs:call_return xmlns:crs="{NS}"><crs:info>{field}'
                      f'<crs:versionID value="{NEW}"/></crs:info><crs:file>{delta}</crs:file>'
                      f'<crs:removed><crs:value><crs:first value="{CHILD}"/>'
                      f'<crs:second><crs:_super><crs:id value="{CHILD}"/></crs:_super>'
                      '<crs:removed value="true"/></crs:second></crs:value></crs:removed></crs:call_return>')
            cut=response.find('519')+1
            write(response[:cut].encode())
            write(response[cut:].encode())

        def snapshot_reply(path,rows,version):
            self.assertEqual(version,NEW)
            self.assertEqual([row['id'] for row,_ in rows],[OTHER])
            self.assertEqual(dict(rows[0][1]),{stream:uuid.UUID(NEW).bytes_le.hex()+'00000000'})
            path.write_bytes(base64.b64decode(frame))
            return external_data.VersionIndex(FileStorage(path))

        repository.session.receive.side_effect=receive
        repository._receive_snapshots=mock.Mock(side_effect=snapshot_reply)
        history=[dict(id=OLD,number=518),dict(id=NEW,number=519)]
        with mock.patch.object(History,'versions',return_value=history):
            proof=cache.refresh_delta(repository,self.cache.directory,plan_only=True)
            self.assertEqual(proof['changed_body_ids'],[OTHER])
            self.assertEqual(proof['removed_ids'],[CHILD])
            self.assertEqual(proof['fetched_streams'],[stream])
            self.assertEqual(self.cache.load_state()[0]['generation'],self.initial['generation'])
            result=cache.refresh_delta(repository,self.cache.directory)
        state,image,_=self.cache.load()
        self.assertEqual(state['repository_version'],NEW)
        self.assertEqual(state['repository_number'],519)
        self.assertNotEqual(result['generation'],self.initial['generation'])
        self.assertEqual({name:image[name] for name in set(image)-cache.SERVICE},
                         {ROOT:self.image[ROOT],OTHER:b'added body',stream:b'added stream'})
        repository.context_graph.assert_not_called()

    def test_update_info_rejects_ambiguous_or_mismatched_target(self):
        from crs_tools.repository.file_exchange import storage_decoder
        for field in ('<crs:verNum>518</crs:verNum>', '<crs:verNum value="519">519</crs:verNum>',
                      '<crs:verNum>519<crs:x/></crs:verNum>', '<crs:verNum>519</crs:verNum>'*2,
                      '<crs:verNum>'+'0'*100+'</crs:verNum>'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                with storage_decoder(self.work/'invalid.bin',context=True,context_target=(519,NEW),
                                     validate_storage=False) as (decode,_):
                    decode((f'<crs:call_return xmlns:crs="{NS}"><crs:info>{field}'
                            f'<crs:versionID value="{NEW}"/></crs:info><crs:file>YQ==</crs:file>'
                            '<crs:removed/></crs:call_return>').encode())

    def test_known_number_is_a_bound_and_not_proof_of_identity(self):
        repo=RepositoryObjects(mock.Mock(platform=self.request['platform']),self.work)
        repo.context_delta=mock.Mock(return_value=({},[],0))
        prior=dict(repository_version=OLD,repository_number=518)
        binding=dict(repository_id=REPO,repository_version=NEW,platform=self.request['platform'])
        good=[dict(id=OLD,number=518),dict(id=NEW,number=519)]
        with mock.patch.object(History,'versions',return_value=good) as versions:
            cache.read_delta(repo,prior,binding)
            versions.assert_called_once_with(include_file=False,since=518)
            for bad in ([good[1]], [dict(id=OTHER,number=518),good[1]],
                        [dict(id=OLD,number=517),good[1]], good+[dict(id=OTHER,number=520)]):
                versions.return_value=bad
                with self.assertRaises(ValueError):
                    cache.read_delta(repo,prior,binding)
        repo.context_delta.assert_called_once_with(OLD,NEW,519)

    def test_update_info_delta_rejects_an_unknown_starting_revision(self):
        repository=RepositoryObjects(mock.Mock(platform=self.request['platform']),self.work)
        repository.session.version.return_value=NEW
        repository.repository_id=mock.Mock(return_value=REPO)
        with mock.patch.object(History,'versions',return_value=[dict(id=NEW,number=519)]):
            with self.assertRaisesRegex(ValueError,'not an earlier version'):
                cache.refresh_delta(repository,self.cache.directory)
        repository.session.receive.assert_not_called()
        self.assertEqual(self.cache.load_state()[0]['generation'],self.initial['generation'])

    def test_cross_cache_cf_refresh_reads_target_bodies_and_only_unmatched_streams(self):
        first, second = CHILD+'.0', CHILD+'.1'
        with cf_records.open_cf_records(Path(self.initial['base_cf'])) as read:
            retained = read(first)[0]
        changed = s.compress(b'target stream')

        def token(raw):
            return s.atom(base64.b64encode(raw).decode('ascii'))

        objects = copy.deepcopy(self.objects)
        for header, *_ in objects.values():
            header[0] = s.atom(6)
            header[7:9] = [token(uuid.UUID(NEW).bytes_le+b'\x11\x22\x33\x44')]*2
        objects[CHILD][0][11][2] = token(hashlib.sha1(retained).digest())
        objects[CHILD][0][11][4] = token(hashlib.sha1(changed).digest())
        frames = joined_snapshots([
            snapshot(ROOT, objects[ROOT], b'target root'),
            snapshot(CHILD, objects[CHILD], b'target child', {second:b'target stream'}),
        ])
        repository = RepositoryObjects(mock.Mock(platform=self.request['platform']), self.work)
        repository.repository_id = mock.Mock(return_value=OTHER)
        repository.session.version.return_value = NEW
        repository.context_graph = mock.Mock(return_value=context(objects))

        def receive(path, rows, version):
            self.assertEqual(version, NEW)
            self.assertEqual({row['id']:dict(streams) for row, streams in rows},
                             {ROOT:{}, CHILD:{second:hashlib.sha1(changed).hexdigest()}})
            path.write_bytes(base64.b64decode(frames))
            return external_data.VersionIndex(FileStorage(path))

        repository._receive_snapshots = mock.Mock(side_effect=receive)
        target = self.work/'target-cache'
        result = cache.refresh_from_cache(repository, target, self.cache.directory)
        repository._receive_snapshots.assert_called_once()
        self.assertEqual(result['reused_streams'], 1)
        self.assertEqual(result['target_streams_to_fetch'], 1)
        state, image, path = cache.Cache(target).load()
        self.assertEqual((state['repository_id'], state['repository_version']), (OTHER, NEW))
        self.assertEqual((image[ROOT], image[CHILD]), (b'target root', b'target child'))
        with cf_records.open_cf_records(path) as read:
            self.assertEqual(read(first), (retained, self.image[first]))
            self.assertEqual(read(second), (changed, b'target stream'))
        self.assertEqual(self.cache.load_state()[0]['generation'], self.initial['generation'])

        repository.session.version.side_effect = [NEW, OLD]
        stale = self.work/'stale-cache'
        with self.assertRaisesRegex(ValueError, 'Repository changed'):
            cache.refresh_from_cache(repository, stale, self.cache.directory)
        self.assertFalse((stale/'current.json').exists())

        with cf_records.open_cf_records(Path(self.initial['base_cf'])) as read:
            retained_second = read(second)[0]
        objects[CHILD][0][11][4] = token(hashlib.sha1(retained_second).digest())
        repository.session.version.side_effect = None
        repository.session.version.return_value = OLD
        repository.context_graph.return_value = context(objects)
        repository._receive_snapshots.reset_mock()
        result = cache.refresh_from_cache(repository, target, self.cache.directory)
        repository._receive_snapshots.assert_not_called()
        self.assertEqual((result['reused_streams'], result['target_streams_to_fetch']), (1, 0))
        state, _, path = cache.Cache(target).load()
        self.assertEqual(state['repository_version'], OLD)
        with cf_records.open_cf_records(path) as read:
            self.assertEqual(read(second)[0], retained_second)

    def test_cross_cache_cf_refresh_reports_revision5_matches_without_using_them(self):
        repository = mock.Mock()
        repository.session.platform = self.request['platform']
        repository.session.version.return_value = NEW
        repository.repository_id.return_value = REPO
        repository.context_graph.return_value = context(self.objects)
        target = self.work/'target-cache'
        result = cache.refresh_from_cache(repository, target, self.cache.directory, plan_only=True)
        self.assertEqual(result['metadata_revisions'], {'5':2})
        self.assertEqual(result['revision5_stream_candidates'], 2)
        self.assertEqual(result['reused_streams'], 0)
        self.assertEqual(result['target_streams_to_fetch'], 2)
        with self.assertRaisesRegex(ValueError, 'no SHA-1 verified streams'):
            cache.refresh_from_cache(repository, target, self.cache.directory)
        repository.cache_snapshots.assert_not_called()
        repository.version_storage.assert_not_called()
        self.assertFalse(target.exists())

    def test_revision6_cache_preserves_packed_streams_through_bootstrap_and_refresh(self):
        from crs_tools.exports import configuration_export
        from crs_tools.exports import export_snapshot
        from crs_tools.exports import partial_baseline
        from crs_tools.repository import repository_metadata

        def pack_uncompressed(raw):
            compressor=zlib.compressobj(0,zlib.DEFLATED,-15)
            return compressor.compress(raw)+compressor.flush()

        def checksum(value):
            return hashlib.sha1(value).hexdigest()

        def token(value):
            return s.atom(base64.b64encode(bytes.fromhex(value)).decode('ascii'))

        first,second=CHILD+'.0',CHILD+'.1'
        streams={first:b'first stream'*80,second:b'second stream'*80}
        original_packed={name:pack_uncompressed(raw) for name,raw in streams.items()}
        objects=copy.deepcopy(self.objects)
        for header,*_ in objects.values():
            header[0]=s.atom(6)
            header[7:9]=[token(uuid.UUID(value).bytes_le.hex()+suffix)
                         for value,suffix in ((OLD,'000000aa'),(NEW,'000000bb'))]
        refs=objects[CHILD][0][11]
        refs[2]=token(checksum(original_packed[first]));refs[4]=token(checksum(original_packed[second]))
        archive=self.work/'revision6.bin'
        archive.write_bytes(base64.b64decode(joined_snapshots((snapshot(ROOT,objects[ROOT],self.image[ROOT]),
            snapshot(CHILD,objects[CHILD],self.image[CHILD],streams,packed_streams=original_packed)))))
        revision6=cache.Cache(self.work/'cache6')
        request=dict(self.request,context=context(objects),platform='8.3.27.1936',storage_file=str(archive),repository_version_after=OLD)
        result=revision6.bootstrap(request)
        state,_,cf=revision6.load_metadata()
        self.assertEqual(state['generation'],result['generation'])
        self.assertEqual(state['objects'][CHILD]['externals'],{name:checksum(packed) for name,packed in original_packed.items()})
        self.assertEqual(export_snapshot.expected_versions(state),configuration_export.source_versions(objects))
        self.assertEqual(partial_baseline.native_versions(cf,state),cache.record_versions(state['objects']))
        with cf_records.open_cf_records(cf) as read:
            for name,packed in original_packed.items():self.assertEqual(read(name),(packed,streams[name]))

        from crs_tools.cache import shared_native
        shared = shared_native.SharedCache(self.work/'shared6', self.work/'pool')
        shared.bootstrap(request)
        shared_state = shared.load_metadata()[0]
        self.assertEqual(shared_state['packed_entries'], state['packed_entries'])

        # A repacked stream has a new version even when its decoded data repeats.
        changed=s.compress(streams[first]);self.assertNotEqual(changed,original_packed[first])
        refs[2]=token(checksum(changed))
        request.update(context=context(objects),repository_version=NEW,repository_version_after=NEW)
        plan=revision6.plan(request)
        self.assertFalse(plan['body_ids'])
        self.assertEqual(plan['fetch'],[dict(object_id=CHILD,streams=[dict(name=first,version=checksum(changed))])])
        request.update(generation=plan['generation'],context_sha256=plan['context_sha256'])
        partial=self.work/'changed-revision6.bin'
        pointer=(revision6.directory/'current.json').read_bytes()
        for packed,valid in [(original_packed[first],False),(changed,True)]:
            partial.write_bytes(base64.b64decode(snapshot(CHILD,objects[CHILD],self.image[CHILD],
                {first:streams[first]},packed_streams={first:packed})))
            selected={CHILD:external_data.VersionIndex(FileStorage(partial))}
            if valid:
                result=revision6.update(request,native_snapshots=selected)
                self.assertEqual(result['fetched_streams'],[first])
                shared_request = dict(request, generation=shared_state['generation'])
                delta = shared.update(shared_request, native_snapshots=selected)
                shared.materialize(delta['generation'], lambda: None)
                rebuilt = cache.Cache(shared.directory).load_state()[0]
                self.assertEqual(rebuilt['packed_entries'], revision6.load_state()[0]['packed_entries'])
                self.assertEqual(rebuilt['objects'][CHILD]['externals'][first], checksum(changed))
            else:
                with self.assertRaisesRegex(ValueError,'Cache packed stream SHA-1 differs'):
                    revision6.update(request,native_snapshots=selected)
                self.assertEqual((revision6.directory/'current.json').read_bytes(),pointer)

        restored=self.work/'restored-revision6.bin'
        revision6.source(dict(request,snapshot_ids=[],storage_output=str(restored)))
        index=external_data.VersionIndex(FileStorage(restored))
        oid,header,_,packed=next(external_data.iter_native(index,{CHILD}))
        self.assertEqual(oid,CHILD)
        self.assertEqual(s.text_bytes(header),s.text_bytes(objects[CHILD]))
        self.assertEqual(packed,{first:changed,second:original_packed[second]})
        self.assertEqual(repository_metadata.stream_versions(header[0]),{name:checksum(value) for name,value in packed.items()})
        sources=revision6.source(dict(request,snapshot_ids=[CHILD]))['snapshots']
        self.assertEqual(sources[0]['description']['local'],repository_metadata.version_bytes(header[0],8).hex())
        state,_,cf=revision6.load_metadata()
        revision6_seed=cache.Cache(self.work/'cache6-seed')
        revision6_seed.initialize(dict(request,seed_cf=str(cf)))
        self.assertEqual(revision6_seed.load_metadata()[0]['objects'],state['objects'])

    def test_complete_source_reads_native_records_from_bound_cf(self):
        state, cf = self.cache.load_state()
        generation = state['generation']
        stream_name = CHILD+'.0'
        with self.cache.open_preparation_source(self.request,self.objects,cf,generation) as (image,index):
            [(oid,description,body,streams)] = external_data.iter_native(
                index,{CHILD},stream_filter=lambda _,name:name==stream_name)
            self.assertEqual(oid,CHILD)
            self.assertEqual(s.text_bytes(description),s.text_bytes(self.objects[CHILD]))
            self.assertEqual(s.inflate(body),image[CHILD])
            self.assertEqual({name:s.inflate(packed) for name,packed in streams.items()},
                             {stream_name:self.image[stream_name]})

        updated = dict(self.objects)
        updated[CHILD] = docs(CHILD,ROOT,version=NEW,streams={CHILD+'.0':OLD,CHILD+'.1':OLD})
        with self.assertRaisesRegex(ValueError,'Refresh cache'):
            with self.cache.open_preparation_source(self.request,updated,cf,generation):
                self.fail('Changed object version accepted')
        with self.assertRaisesRegex(ValueError,'generation changed'):
            with self.cache.open_preparation_source(self.request,self.objects,cf,'old-generation'):
                self.fail('Inactive generation accepted')

    def test_file_source_and_bootstrap_do_not_exchange_aggregate_base64(self):
        from crs_tools.formats.native_storage_file import FileStorage
        path=self.work/'source.bin'
        request=dict(self.request,snapshot_ids=[CHILD])
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Full decoded CF loaded')):
            index=cf_container.detect_format
            with mock.patch.object(cf_container,'detect_format',wraps=index) as detect:
                result=self.cache.source(dict(request,storage_output=str(path)))
                detect.assert_called_once()
        self.assertNotIn('storage',result)
        self.assertEqual(result['storage_file'],str(path.resolve()))
        self.assertEqual(len(result['snapshots']),1)
        encoded=self.cache.source(request)
        self.assertEqual(encoded['snapshots'],result['snapshots'])
        self.assertEqual(base64.b64decode(encoded['storage']),path.read_bytes())
        request=dict(self.request,storage_file=str(path),repository_version_after=OLD)
        fresh=cache.Cache(self.work/'file-bootstrap')
        # CF member headers include local temporary-file timestamps.
        with mock.patch.object(cf_records.cf_container,'epoch2int',return_value=0), \
             mock.patch.object(fresh,'publish',wraps=fresh.publish) as publish:
            result=fresh.bootstrap(request)
        members=publish.call_args.args[0]
        self.assertTrue(all(isinstance(members[name],cf_records.RecordUpdate) for name in set(self.image)-cache.SERVICE))
        _,image,_=fresh.load()
        for name in set(self.image)-cache.SERVICE:self.assertEqual(image[name],self.image[name])
        self.assertEqual(external_data.extract(FileStorage(path),CHILD)['object_id'],CHILD)
        reference=self.work/'eager.cf'
        with mock.patch.object(cf_records.cf_container,'epoch2int',return_value=0):
            cf_records.write_cf(reference,{name:image[name] for name in members})
        self.assertEqual(Path(result['base_cf']).read_bytes(),reference.read_bytes())

    def test_file_source_rejects_late_checksum_and_leaves_no_output(self):
        state,cf=self.cache.load_state()
        path=self.work/'damaged-source.bin'
        broken=dict(state,entries=dict(state['entries']))
        broken['entries'][CHILD+'.1']='0'*64
        with mock.patch.object(self.cache,'load_state',return_value=(broken,cf)):
            with self.assertRaisesRegex(ValueError,'Cache entry checksum mismatch'):
                self.cache.source(dict(self.request,snapshot_ids=[CHILD],storage_output=str(path)))
        self.assertFalse(path.exists())
        self.assertEqual(list(self.work.glob('damaged-source.bin.*.tmp')),[])

    def test_file_source_checks_cf_stability_before_publication(self):
        _,cf=self.cache.load_state()
        path=self.work/'interrupted-source.bin'
        original=cache.digest

        def touch_after_last_record(raw):
            if raw==self.image[CHILD+'.1']:
                initial=cf.stat()
                os.utime(cf,ns=(initial.st_atime_ns,initial.st_mtime_ns-2_000_000_000))
            return original(raw)

        with mock.patch.object(cache,'digest',side_effect=touch_after_last_record):
            with self.assertRaisesRegex(ValueError,'CF changed while reading selected records'):
                self.cache.source(dict(self.request,snapshot_ids=[CHILD],storage_output=str(path)))
        self.assertFalse(path.exists())
        self.assertEqual(list(self.work.glob('interrupted-source.bin.*.tmp')),[])

    def test_file_source_retains_decoded_image_budget(self):
        path=self.work/'oversized-source.bin'
        budget=sum(map(len,self.image.values()))-1
        with cache.limits.scope({'image_bytes':budget}):
            with self.assertRaisesRegex(ValueError,'Oversized selected CF image'):
                self.cache.source(dict(self.request,snapshot_ids=[],storage_output=str(path)))
        self.assertFalse(path.exists())

    def test_version_index_reuses_memory_and_file_records_for_repeated_lookups(self):
        from crs_tools.formats.native_storage_file import FileStorage
        raw=base64.b64decode(self.bootstrap_request()['storage'])
        path=self.work/'indexed-version.bin';path.write_bytes(raw)
        expected=external_data.extract_many(raw,{ROOT,CHILD})
        memory=external_data.VersionIndex(raw);file=external_data.VersionIndex(FileStorage(path))
        self.assertIs(memory.payloads.data,raw)
        with mock.patch.object(external_data,'records',side_effect=AssertionError('Repeated physical index')):
            for reader in (memory,file):
                selected=external_data.extract_many(reader,{CHILD,ROOT})
                self.assertEqual(tuple(selected),tuple(expected))
                self.assertEqual(selected,expected)
                self.assertEqual(external_data.extract(reader,CHILD),expected[CHILD])
                with self.assertRaisesRegex(ValueError,'Object missing'):
                    external_data.extract(reader,OTHER)
            path.write_bytes(raw+b'changed')
            with self.assertRaisesRegex(ValueError,'Storage file changed after validation'):
                external_data.extract(file,CHILD)

    def test_bootstrap_without_seed_preserves_all_native_payloads(self):
        fresh=cache.Cache(self.work/'fresh')
        request=self.bootstrap_request();request.pop('seed_cf')
        fresh.bootstrap(request)
        state,image,_=fresh.load()
        for key in set(self.image)-cache.SERVICE:self.assertEqual(image[key],self.image[key])
        self.assertEqual(image['root'].decode('utf-8-sig'),'{2,'+ROOT+',}')
        version=s.Parser(image['version'].decode('utf-8-sig')).documents()
        self.assertEqual(s.val(version[0][0][0]),'216')
        self.assertEqual(state['objects'],self.cache.load()[0]['objects'])

    def test_bootstrap_rejects_stale_head_incomplete_data_and_unsupported_profile(self):
        request=self.bootstrap_request()
        for extra in [dict(repository_version_after=NEW),dict(platform='8.5.4.1878'),
                      dict(storage=snapshot(ROOT,self.objects[ROOT],b'root body'))]:
            fresh=cache.Cache(self.work/uuid.uuid4().hex)
            with self.subTest(extra=list(extra)),self.assertRaises(ValueError):fresh.bootstrap(dict(request,**extra))
            self.assertFalse((fresh.directory/'current.json').exists())

    def test_file_bootstrap_rejects_changed_input_and_removes_incomplete_cf(self):
        source=self.work/'version.bin'
        source.write_bytes(base64.b64decode(self.bootstrap_request()['storage']))
        request=dict(self.request,storage_file=str(source),repository_version_after=OLD)
        fresh=cache.Cache(self.work/'rejected-bootstrap')
        write=cf_records.write_cf

        def mutate(*args,**kwargs):
            with source.open('ab') as stream:stream.write(b'changed after bootstrap verification')
            return write(*args,**kwargs)

        with mock.patch.object(cf_records,'write_cf',side_effect=mutate), \
             self.assertRaisesRegex(ValueError,'Storage file changed after validation'):
            fresh.bootstrap(request)
        self.assertFalse((fresh.directory/'current.json').exists())
        self.assertEqual(list((fresh.directory/'generations').iterdir()),[])

    def test_file_cache_uses_explicit_total_limits_and_keeps_memory_defaults(self):
        initial=self.bootstrap_request()
        source=self.work/'native-version.bin'
        source.write_bytes(base64.b64decode(initial['storage']))
        request={key:value for key,value in initial.items() if key!='storage'}
        request['storage_file']=str(source)
        fresh=cache.Cache(self.work/'file-cache');projected=self.work/'projected.bin'
        with resource_limits.scope({}),mock.patch.multiple(cf_records,MAX_CF_BYTES=64,MAX_IMAGE_BYTES=64):
            fresh.bootstrap(request)
            state,cf=fresh.load_state()
            self.assertGreater(cf.stat().st_size,64)
            with fresh.open_image(state,cf) as image:
                self.assertEqual(image[CHILD],self.image[CHILD])
            fresh.source(dict(self.request,snapshot_ids=[],storage_output=str(projected)))
            with self.assertRaisesRegex(ValueError,'oversized'):
                fresh.load()
            with self.assertRaisesRegex(ValueError,'Oversized decoded initial'):
                cache.Cache(self.work/'memory-cache').bootstrap(initial)
        for policy,error in ((dict(image_bytes=64),'Oversized decoded initial'),(dict(cf_bytes=64),'Oversized ibcmd result')):
            rejected=cache.Cache(self.work/next(iter(policy)))
            with resource_limits.scope(policy),self.assertRaisesRegex(ValueError,error):rejected.bootstrap(request)
            self.assertFalse((rejected.directory/'current.json').exists())
        disk=cache.Cache(self.work/'disk-full-cache')
        with mock.patch.object(resource_limits.OutputSpace,'require',side_effect=ValueError('Insufficient disk space')):
            with self.assertRaisesRegex(ValueError,'Insufficient disk space'):disk.bootstrap(request)
        self.assertFalse((disk.directory/'current.json').exists())
        self.assertEqual(list((disk.directory/'generations').iterdir()),[])

    def test_file_source_can_exceed_default_container_size_and_checks_disk(self):
        image=dict(self.image);image[CHILD+'.0']=os.urandom(16384)
        self.cache.publish(image,self.cache.load_state()[0])
        args=dict(self.request,snapshot_ids=[]);output=self.work/'large-file-source.bin'
        with resource_limits.scope({}),mock.patch.object(s,'MAX_STORAGE_BYTES',8192), \
             mock.patch.object(external_data,'MAX_STORAGE_BYTES',8192):
            self.cache.source(dict(args,storage_output=str(output)))
            self.assertGreater(output.stat().st_size,8192)
            with self.assertRaisesRegex(ValueError,'storage exceeds'):
                self.cache.source(args)
        blocked=self.work/'disk-full-source.bin'
        with mock.patch.object(resource_limits.OutputSpace,'require',side_effect=ValueError('Insufficient disk space')):
            with self.assertRaisesRegex(ValueError,'Insufficient disk space'):
                self.cache.source(dict(args,storage_output=str(blocked)))
        self.assertFalse(blocked.exists())
        self.assertFalse(list(self.work.glob('disk-full-source.bin.*.tmp')))

    def test_unchanged_cache_needs_no_snapshots_or_repacking(self):
        plan=self.cache.plan(self.request)
        self.assertEqual(plan['fetch'],[])
        request=dict(self.request,generation=plan['generation'],context_sha256=plan['context_sha256'],repository_version_after=OLD,snapshots={})
        with mock.patch.object(cf_records,'write_cf',side_effect=AssertionError('Unnecessary repacking')),\
             mock.patch.object(cf_records,'replace_records',side_effect=AssertionError('Unnecessary replacement')):
            result=self.cache.update(request)
        self.assertEqual(result['generation'],self.initial['generation'])

    def test_only_changed_body_is_fetched_and_other_records_are_identical(self):
        objects=copy.deepcopy(self.objects);objects[CHILD][0][7]=objects[CHILD][0][8]=s.atom(NEW)
        request=dict(self.request,context=context(objects));plan=self.cache.plan(request)
        self.assertEqual(plan['fetch'],[dict(object_id=CHILD,streams=[])])
        result=self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],b'new body')})
        state,image,_=self.cache.load()
        self.assertEqual(result['changed_body_ids'],[CHILD]);self.assertEqual(image[CHILD],b'new body')
        for key in self.image.keys()-{CHILD,'versions'}:self.assertEqual(image[key],self.image[key])
        self.assertEqual(state['repository_version'],NEW)

    def test_stream_only_update_requests_one_stream_and_preserves_other_stream(self):
        objects=copy.deepcopy(self.objects);objects[CHILD][0][11][2]=s.atom(NEW)
        plan=self.cache.plan(dict(self.request,context=context(objects)))
        self.assertEqual(plan['body_ids'],[])
        self.assertEqual([row['name'] for row in plan['fetch'][0]['streams']],[CHILD+'.0'])
        result=self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],self.image[CHILD],{CHILD+'.0':b'changed stream'})})
        _,image,_=self.cache.load()
        self.assertEqual(result['fetched_streams'],[CHILD+'.0']);self.assertEqual(image[CHILD+'.0'],b'changed stream')
        self.assertEqual(image[CHILD+'.1'],b'second');self.assertEqual(image[CHILD],self.image[CHILD])

    def file_snapshot(self):
        objects=copy.deepcopy(self.objects)
        objects[CHILD][0][8]=s.atom(NEW)
        objects[CHILD][0][11][2]=s.atom(NEW)
        path=self.work/'selected.bin'
        path.write_bytes(base64.b64decode(snapshot(CHILD,objects[CHILD],b'new body',{CHILD+'.0':b'new stream'})))
        return context(objects),path,external_data.VersionIndex(FileStorage(path))

    def test_python_refresh_uses_verified_files_and_preserves_unchanged_packed_records(self):
        objects=copy.deepcopy(self.objects)
        objects[ROOT][0][8]=objects[CHILD][0][8]=s.atom(NEW)
        objects[CHILD][0][11][2]=s.atom(NEW)
        new_stream=CHILD+'.0'
        payloads={ROOT:snapshot(ROOT,objects[ROOT],b'new root'),
                  CHILD:snapshot(CHILD,objects[CHILD],b'new body',{new_stream:b'new stream'})}
        descriptions={oid:snapshot_descriptor(oid,description) for oid,description in objects.items()}
        session=mock.Mock(platform=self.request['platform'])
        session.version.return_value=NEW
        repository=RepositoryObjects(session,self.work)
        repository.repository_id=mock.Mock(return_value=REPO)
        repository.context_graph=mock.Mock(return_value=context(objects))
        repository.descriptions=mock.Mock(return_value=descriptions)
        repository.version_storage=mock.Mock(side_effect=AssertionError('Unexpected complete version'))
        calls=[]

        def receive(method,write,build_params):
            params=ET.Element('params',{'xmlns:crs':NS})
            build_params(params)
            params=ET.fromstring(ET.tostring(params))
            requested=[row.find(Q+'first').get('value') for row in params.find(Q+'requested')]
            streams={row.find(Q+'first').get('value'):
                     [(item.find(Q+'first').get('value'),item.find(f'.//{Q}verID').get('value'))
                      for item in row.find(f'{Q}second/{Q}externals')]
                     for row in params.find(Q+'changes')}
            calls.append((method,params.find(Q+'clientVerID').get('value'),requested,streams))
            encoded=joined_snapshots([payloads[oid] for oid in requested])
            write(f'<call_return xmlns="{NS}"><snapshots><data>{encoded}</data></snapshots></call_return>'.encode())

        session.receive.side_effect=receive
        old,_=cf_records.record_fingerprints(self.initial['base_cf'])
        with mock.patch.object(cf_records,'MAX_CF_BYTES',64), \
             mock.patch.object(cache,'inventory',wraps=cache.inventory) as inventory:
            _,result,_=cache.refresh(repository,self.cache.directory)
        self.assertEqual(inventory.call_count,2)  # Planning before the request, then validating the generation once.
        self.assertEqual(calls,[('DevDepot_updateObjects',NEW,[ROOT,CHILD],
                                {ROOT:[],CHILD:[(new_stream,uuid.UUID(NEW).bytes_le.hex()+'00000000')]})])
        repository.version_storage.assert_not_called()
        self.assertEqual(list(self.work.glob('cache-refresh-*')),[])
        state,image,_=self.cache.load()
        self.assertEqual(state['repository_version'],NEW)
        self.assertEqual({name:image[name] for name in (ROOT,CHILD,new_stream)},
                         {ROOT:b'new root',CHILD:b'new body',new_stream:b'new stream'})
        actual,_=cf_records.record_fingerprints(result['base_cf'])
        untouched=set(old)-{ROOT,CHILD,new_stream,'versions'}
        self.assertEqual({name:actual[name] for name in untouched},{name:old[name] for name in untouched})

    def test_batch_splits_only_when_reading_a_large_or_valid_incomplete_group(self):
        repository=RepositoryObjects(mock.Mock(),self.work)
        descriptions={oid:snapshot_descriptor(oid,row) for oid,row in self.objects.items()}
        fetch=[dict(object_id=oid,streams=[]) for oid in descriptions]
        encoded={oid:snapshot(oid,row,self.image[oid]) for oid,row in self.objects.items()}
        for mode in ('413','subset','unexpected'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(dir=self.work) as temporary:
                calls=[]
                def receive(path,rows,version):
                    ids=[obj['id'] for obj,_ in rows]
                    calls.append((ids,version))
                    if len(ids)>1:
                        if mode=='413':
                            raise RepositoryHTTPError(413,'DevDepot_updateObjects')
                        if mode=='subset':
                            ids=ids[:1]
                        else:
                            ids=ids+[OTHER]
                    values=[encoded.get(oid) or snapshot(oid,docs(oid,ROOT),b'extra') for oid in ids]
                    path.write_bytes(base64.b64decode(joined_snapshots(values)))
                    return external_data.VersionIndex(FileStorage(path))

                with mock.patch.object(repository,'_receive_snapshots',side_effect=receive):
                    if mode=='unexpected':
                        with self.assertRaisesRegex(ValueError,'unrequested objects'):
                            repository.cache_snapshots(descriptions,NEW,fetch,Path(temporary))
                        self.assertEqual(calls,[([ROOT,CHILD],NEW)])
                    else:
                        indexes=repository.cache_snapshots(descriptions,NEW,fetch,Path(temporary))
                        self.assertEqual(calls,[([ROOT,CHILD],NEW),([ROOT],NEW),([CHILD],NEW)])
                        self.assertEqual({oid:list(index.entries) for oid,index in indexes.items()},
                                         {ROOT:[ROOT],CHILD:[CHILD]})
                        self.assertEqual(len(list(Path(temporary).iterdir())),2)

    def test_native_snapshot_rejects_an_index_with_an_unplanned_object(self):
        current,path,_=self.file_snapshot()
        selected=base64.b64encode(path.read_bytes()).decode()
        extra=snapshot(ROOT,self.objects[ROOT],self.image[ROOT])
        path.write_bytes(base64.b64decode(joined_snapshots([selected,extra])))
        index=external_data.VersionIndex(FileStorage(path))
        request=dict(self.request,context=current,repository_version=NEW,repository_version_after=NEW)
        plan=self.cache.plan(request)
        request.update(generation=plan['generation'],context_sha256=plan['context_sha256'])
        with self.assertRaisesRegex(ValueError,'snapshot object differs from plan'):
            self.cache.update(request,native_snapshots={CHILD:index})
        self.assertEqual(self.cache.load_state()[0]['generation'],self.initial['generation'])

    def test_native_snapshot_replacement_rejects_source_changes_before_publish(self):
        current,path,index=self.file_snapshot()
        request=dict(self.request,context=current,repository_version=NEW,repository_version_after=NEW)
        plan=self.cache.plan(request)
        request.update(generation=plan['generation'],context_sha256=plan['context_sha256'])
        replace=cf_records.replace_records

        def mutate(*args,**kwargs):
            with path.open('ab') as stream:stream.write(b'changed after cache verification')
            return replace(*args,**kwargs)

        with mock.patch.object(cf_records,'replace_records',side_effect=mutate), \
             self.assertRaisesRegex(ValueError,'Storage file changed after validation'):
            self.cache.update(request,native_snapshots={CHILD:index})
        self.assertEqual(self.cache.load_state()[0]['generation'],self.initial['generation'])

    def test_new_and_deleted_entries_follow_the_complete_context(self):
        objects={ROOT:self.objects[ROOT],OTHER:docs(OTHER,ROOT,NEW)}
        plan=self.cache.plan(dict(self.request,context=context(objects)))
        self.assertEqual(plan['new_ids'],[OTHER]);self.assertEqual(plan['removed_ids'],[CHILD])
        result=self.update(objects,{OTHER:snapshot(OTHER,objects[OTHER],b'new object')})
        _,image,_=self.cache.load()
        self.assertEqual(image[OTHER],b'new object')
        self.assertFalse({CHILD,CHILD+'.0',CHILD+'.1'}&image.keys())
        self.assertEqual(set(cache.versions(image['versions'])),set(image)|{''})
        self.assertEqual(result['removed_ids'],[CHILD])

    def test_removed_stream_does_not_request_object_contents(self):
        objects=copy.deepcopy(self.objects);objects[CHILD][0][11]=[s.atom(1),s.atom(CHILD+'.0',True),s.atom(OLD)]
        self.assertEqual(self.cache.plan(dict(self.request,context=context(objects)))['fetch'],[])
        self.update(objects);self.assertNotIn(CHILD+'.1',self.cache.load()[1])

    def test_foreign_repository_platform_and_root_are_rejected(self):
        for extra in [dict(repository_id=OTHER),dict(platform='8.5.4.1878')]:
            with self.subTest(extra=extra),self.assertRaisesRegex(ValueError,'another repository'):
                self.cache.plan(dict(self.request,**extra))

    def test_racing_repository_or_cache_generation_cannot_publish(self):
        for extra in [dict(repository_version_after=OLD),dict(generation='f'*32),dict(context_sha256='wrong')]:
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.update(**extra)
            self.assertEqual(self.cache.load()[0]['generation'],self.initial['generation'])

    def test_cache_file_tampering_is_detected(self):
        path=Path(self.initial['base_cf']);path.write_bytes(path.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'CF checksum'):self.cache.load()

    def test_verified_image_checks_unread_entries_and_repeated_reads_share_size_budget(self):
        state,path=self.cache.load_state()
        with resource_limits.scope(dict(image_bytes=sum(map(len,self.image.values())))):
            with self.cache.open_image(state,path) as image:
                self.assertEqual(image[CHILD],self.image[CHILD])
                self.assertEqual(image[CHILD],self.image[CHILD])
        wrong=dict(state,entries=dict(state['entries'],**{CHILD+'.1':'0'*64}))
        with self.assertRaisesRegex(ValueError,'Cache entry checksum mismatch'):
            with self.cache.open_image(wrong,path):
                self.fail('An unread stream hash was not verified')

    def test_missing_snapshot_or_unrequested_stream_cannot_advance_cache(self):
        objects=copy.deepcopy(self.objects);objects[CHILD][0][8]=s.atom(NEW)
        with self.assertRaisesRegex(ValueError,'planned snapshots'):self.update(objects)
        with self.assertRaisesRegex(ValueError,'unrequested cache streams'):
            self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],b'new',{CHILD+'.0':b'unrequested'})})
        self.assertEqual(self.cache.load()[0]['generation'],self.initial['generation'])

    def test_changed_body_with_unchanged_version_is_rejected(self):
        objects=copy.deepcopy(self.objects);objects[CHILD][0][11][2]=s.atom(NEW)
        with self.assertRaisesRegex(ValueError,'without a changed repository version'):
            self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],b'wrong',{CHILD+'.0':b'changed'})})

    def test_partial_external_reader_is_opt_in_and_rejects_foreign_names(self):
        data=base64.b64decode(snapshot(CHILD,self.objects[CHILD],b'child body',{CHILD+'.0':b'first'}))
        with self.assertRaisesRegex(ValueError,'versions/manifest'):external_data.extract_many(data)
        self.assertEqual(len(external_data.extract_many(data,partial_externals=True)[CHILD]['externals']),1)
        data=base64.b64decode(snapshot(CHILD,self.objects[CHILD],b'child body',{OTHER+'.0':b'foreign'}))
        with self.assertRaisesRegex(ValueError,'versions/manifest'):external_data.extract_many(data,partial_externals=True)

    def test_feature_owned_streams_are_valid_but_foreign_and_ambiguous_owners_are_not(self):
        objects=copy.deepcopy(self.objects)
        objects[CHILD][0][13]=[s.atom(1),s.atom(OTHER)]
        refs=objects[CHILD][0][11];refs[0]=s.atom(3);refs.extend([s.atom(OTHER+'.2',True),s.atom(OLD)])
        _,records,_=cache.inventory(context(objects))
        self.assertIn(OTHER+'.2',records[CHILD]['externals'])
        objects[CHILD][0][13]=[s.atom(0)]
        with self.assertRaisesRegex(ValueError,'stream ownership'):cache.inventory(context(objects))
        objects[CHILD][0][13]=[s.atom(1),s.atom(ROOT)]
        with self.assertRaisesRegex(ValueError,'Ambiguous'):cache.inventory(context(objects))

    def test_compact_bootstrap_context_preserves_all_compared_metadata(self):
        objects=copy.deepcopy(self.objects)
        objects[CHILD][1]=[s.atom('large ignored document')]*1000
        encoded=context(objects)
        root,records,full=cache.inventory(encoded)
        compact_root,compact_records,small=cache.inventory(encoded,compact=True)
        self.assertEqual((compact_root,compact_records),(root,records))
        self.assertEqual(len(small[CHILD]),1)
        self.assertEqual(small[CHILD][0][12:],[None]*5)
        for oid in full:
            cache.serialization_context.validate_metadata(full[oid][0],small[oid][0],oid)
        small[CHILD][0][8]=s.atom(NEW)
        with self.assertRaisesRegex(ValueError,'fields=8'):
            cache.serialization_context.validate_metadata(full[CHILD][0],small[CHILD][0],CHILD)
        objects[CHILD][0][13]=[s.atom(1),s.atom(ROOT)]
        with self.assertRaisesRegex(ValueError,'Ambiguous'):cache.inventory(context(objects),compact=True)

    def test_complete_version_can_exceed_one_record_limit_and_still_validates_checksums(self):
        with resource_limits.scope(dict(record_bytes=8192)):
            limit=resource_limits.get('record_bytes')
            payload=s.storage([b'a'*(limit//2),b'b'*(limit//2)],s.text_bytes([[s.atom(0),s.atom(0)]]))
            self.assertGreater(len(payload),limit)
            s.validate_storage(payload)
            values,manifest=external_data.records(payload)
        self.assertEqual(len(values),3)
        self.assertEqual(s.render(manifest),'{0,0}')
        with mock.patch.object(external_data,'MAX_STORAGE_BYTES',len(payload)-1):
            with self.assertRaisesRegex(ValueError,'Unsupported version storage'):external_data.records(payload)
        damaged=bytearray(payload);damaged[20]^=1
        with self.assertRaisesRegex(ValueError,'checksum'):external_data.records(bytes(damaged))
        with self.assertRaisesRegex(ValueError,'checksum'):s.validate_storage(bytes(damaged))
        with mock.patch.object(s,'MAX_STORAGE_BYTES',len(payload)-1):
            with self.assertRaisesRegex(ValueError,'oversized'):s.validate_storage(payload)

    def test_large_cached_source_passes_the_same_decoder_as_preparation(self):
        from crs_tools.changes import serialization_context
        image=dict(self.image)
        # Incompressible streams exceed even the old permissive base64 bound.
        image[CHILD+'.0']=os.urandom(12*1024*1024)
        image[CHILD+'.1']=os.urandom(12*1024*1024)
        seed=self.work/'large-seed.cf'
        cf_records.write_cf(seed,image)
        large_cache=cache.Cache(self.work/'large-cache')
        large_cache.initialize(dict(self.request,seed_cf=str(seed)))
        result=large_cache.source(dict(self.request,snapshot_ids=[CHILD]))
        old_record_limit = 16*1024*1024
        self.assertGreater(len(result['storage']),old_record_limit*2)
        data=serialization_context.decode(result['storage'],'Oversized version storage')
        s.validate_storage(data)
        records=external_data.extract_many(data,{CHILD})[CHILD]
        for row in records['externals']:
            self.assertEqual(s.inflate(base64.b64decode(row['data'])),image[row['name']])

    def test_interrupted_write_keeps_previous_generation_and_releases_lock(self):
        def interrupted(source,target,*args,**kwargs):
            Path(target).write_bytes(b'incomplete CF');raise OSError('disk failure')
        with mock.patch.object(cf_records,'replace_records',side_effect=interrupted):
            with self.assertRaises(OSError):self.update()
        self.assertEqual(self.cache.load()[0]['generation'],self.initial['generation'])
        self.assertFalse((self.cache.directory/'write.lock').exists())

    def test_incremental_plan_and_update_do_not_decode_unchanged_oversized_record(self):
        from crs_tools.runtime import resource_limits
        image=dict(self.image);name=CHILD+'.1';image[name]=b'opaque unchanged content '*2000
        state=self.cache.load_state()[0];self.cache.publish(image,state)
        initial,source=self.cache.load_state();original=source.read_bytes();packed=s.compress(image[name]);inflate=s.inflate
        objects=copy.deepcopy(self.objects);objects[CHILD][0][7]=objects[CHILD][0][8]=s.atom(NEW)
        def checked(value):
            if value==packed:raise AssertionError('Unchanged opaque record decoded')
            return inflate(value)
        with resource_limits.scope(dict(record_bytes=2048)),mock.patch.object(s,'inflate',side_effect=checked),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Full CF image decoded')):
            result=self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],b'changed body')})
        self.assertEqual(source.read_bytes(),original)
        current,after=self.cache.load_state()
        self.assertEqual(current['packed_entries'][name],initial['packed_entries'][name])
        self.assertEqual(current['entries'][name],initial['entries'][name]);self.assertNotEqual(after,source)
        self.assertEqual(result['fetched_streams'],[]);self.assertEqual(self.cache.load()[1][name],image[name])

    def test_cache_without_packed_fingerprints_can_advance_without_full_decode(self):
        state,source=self.cache.load_state();state.pop('packed_entries')
        path=source.parent/'repository-state.json';raw=json.dumps(state).encode();path.write_bytes(raw)
        (self.cache.directory/'current.json').write_text(json.dumps(dict(generation=state['generation'],state_sha256=cache.digest(raw))))
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Full CF decoded during migration')):
            result=self.update()
        self.assertNotEqual(result['generation'],state['generation']);self.assertIn('packed_entries',self.cache.load_state()[0])

    def test_metadata_only_loading_still_validates_service_versions_and_root(self):
        state=self.cache.load_state()[0]
        wrong=dict(self.image);versions=cache.versions(wrong['versions']);versions[CHILD]=NEW
        wrong['versions']=s.text_bytes([[s.atom(1),s.atom(len(versions))]+[value for key,version in versions.items() for value in (s.atom(key,True),s.atom(version))]])
        self.cache.publish(wrong,state)
        with self.assertRaisesRegex(ValueError,'versions differ'):self.cache.plan(self.request)
        wrong=dict(self.image);wrong['root']=s.text_bytes([[s.atom(2),s.atom(OTHER)]]);self.cache.publish(wrong,state)
        with self.assertRaisesRegex(ValueError,'root differs'):self.cache.plan(self.request)

    def test_parallel_writer_cannot_enter_cache(self):
        with self.cache.locked():
            with self.assertRaisesRegex(ValueError,'already running'):self.update()

    def test_source_snapshots_and_full_storage_are_built_from_cached_records(self):
        request=dict(self.request,snapshot_ids=[CHILD])
        result=self.cache.source(request)
        self.assertEqual([row['object_id'] for row in result['snapshots']],[CHILD])
        selected=result['snapshots'][0]
        from crs_tools.changes import serialization_context
        frame=serialization_context.read(dict(context=self.request['context'],snapshot=selected['snapshot']),CHILD)
        self.assertEqual(s.inflate(frame.data),self.image[CHILD])
        records=external_data.extract_many(base64.b64decode(result['storage']))
        self.assertEqual(set(records),set(self.objects))
        self.assertEqual({row['name'] for row in records[CHILD]['externals']},{CHILD+'.0',CHILD+'.1'})
        for row in records[CHILD]['externals']:
            self.assertEqual(s.inflate(base64.b64decode(row['data'])),self.image[row['name']])

    def test_source_cannot_use_stale_cache_or_invalid_snapshot_selection(self):
        for extra in [dict(repository_version=NEW,snapshot_ids=[CHILD]),dict(snapshot_ids=[OTHER]),dict(snapshot_ids=[CHILD,CHILD])]:
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.cache.source(dict(self.request,**extra))

    def test_service_generation_changes_when_body_bytes_repeat_but_object_version_changes(self):
        objects=copy.deepcopy(self.objects);generations=[]
        for version in (NEW,OTHER):
            objects[CHILD][0][8]=s.atom(version)
            self.update(objects,{CHILD:snapshot(CHILD,objects[CHILD],self.image[CHILD])},
                        repository_version=version,repository_version_after=version)
            generations.append(cache.versions(self.cache.load()[1]['versions'])['versions'])
        self.assertNotEqual(*generations)


if __name__=='__main__':unittest.main()
