"""MCP object reads against bounded HTTP/TCP protocol fixtures, without OneScript."""
import base64
import copy
import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
import tempfile
import sys
import unittest
from unittest import mock
from uuid import UUID
from xml.etree import ElementTree as ET

import test_agent_mcp as protocol
from test_version_labels import OSCRIPT, ROOT as PROJECT
from test_repository_cache import CHILD, ROOT, OLD, NEW, docs, joined_snapshots, snapshot, snapshot_descriptor
from crs_tools.changes import commit_inspection
from crs_tools.repository import external_data
from crs_tools.formats import native_metadata as native
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository import repository_metadata
from crs_tools.repository.repository_objects import RepositoryObjects


Q = '{' + protocol.CRS_NS + '}'


def element(parent, name, value=None):
    attrs = {} if value is None else {'value': str(value)}
    return ET.SubElement(parent, Q + name, attrs)


class Fixture:
    def __init__(self, mode, *, shared_version=False):
        self.mode = mode
        self.stream = CHILD + '.0'
        self.root = docs(ROOT, native.ZERO)
        self.child = docs(CHILD, ROOT, streams={self.stream: OLD})
        self.child_version = 1 if shared_version else 3
        self.child[0][5] = native.atom(self.child_version)
        if mode.startswith('extension'):
            self.wire_stream=hashlib.sha1(native.compress(b'Module')).hexdigest()
            for record in (self.root,self.child):
                header=record[0]
                header[0]=native.atom(6)
                header[7]=native.atom(base64.b64encode(bytes.fromhex('11'*20)).decode())
                header[8]=native.atom(base64.b64encode(bytes.fromhex('22'*20)).decode())
            self.child[0][11][2]=native.atom(base64.b64encode(bytes.fromhex(self.wire_stream)).decode())
        self.stats = 0
        self.versions = 0
        self.snapshots = []
        self.requested_versions = []
        self.references = []

    def reply(self, call):
        method = call.get('name')
        root = ET.Element(Q + 'call_return')
        params = call.find(Q + 'params')
        if method == 'DevDepot_depotInfo':
            element(root, 'ok', 'true')
            info = element(element(root, 'info'), 'info')
            element(info, 'depotID', OLD)
            if self.mode != 'no_root_id':
                element(info, 'rootID', CHILD if self.mode == 'wrong_root' else ROOT)
        elif method == 'DevDepot_latestVerID':
            self.versions += 1
            raced = self.mode == 'repository_race' and self.versions == 2
            element(root, 'verID', OLD if raced else NEW)
        elif method == 'DevDepot_devObjectsStatistic':
            self.stats += 1
            if self.mode == 'statistics_rejected':
                element(root, 'ok', 'false')
            refs = [node.get('value') for node in params.find(Q + 'objRefs')]
            self.references.append(refs)
            group = element(root, 'statMap')
            for oid, version in ((ROOT, 1), (CHILD, self.child_version)):
                if refs and oid not in refs:
                    continue
                row = element(group, 'value')
                element(row, 'first', oid)
                raced = self.mode == 'statistics_race' and self.stats == 2 and oid == CHILD
                element(element(row, 'second'), 'verNum', version + raced)
        elif method == 'DevDepot_versionObjects':
            version = int(params.find(Q + 'verNum').get('value'))
            self.requested_versions.append(version)
            group = element(root, 'objects')
            for index, (object_version, name, document) in enumerate(
                    ((1,'Repository',self.root),(self.child_version,'Products',self.child))):
                if object_version!=version:
                    continue
                metadata=document[0]
                row=element(group,'value')
                element(row,'first',index)
                info=element(element(row,'second'),'info')
                identity=element(info,'_super')
                for field, i in [('id', 1), ('classID', 2)]:
                    element(identity,field,native.val(metadata[i]))
                for field, i in [('parentID', 3), ('ownerID', 4), ('verNum', 5), ('selfVerNum', 6)]:
                    element(info,field,native.val(metadata[i]))
                for field, value in [('name', name), ('pos', 0), ('removed', 'false')]:
                    element(info,field,value)
                versions=element(info,'version')
                for key, i in [('original', 7), ('local', 8)]:
                    token=repository_metadata.version_bytes(metadata,i).hex()
                    if self.mode=='extension_wrong_tail' and key=='local':
                        token=token[:32]+'ff'*4
                    element(versions,key,token)
        elif method == 'DevDepot_updateObjects':
            change = params.find(f'{Q}changes/{Q}value/{Q}second')
            externals = change.findall(f'{Q}externals/{Q}value')
            streams = [(e.find(Q + 'first').get('value'), e.find(f'.//{Q}verID').get('value')) for e in externals]
            requested = params.find(f'{Q}requested/{Q}value/{Q}second')
            self.snapshots.append((params.find(Q + 'clientVerID').get('value'), requested.find(Q + 'verNum').get('value'),
                                   change.find(f'{Q}_super/{Q}verNum').get('value'), streams))
            if params.find(f'{Q}requested/{Q}value/{Q}first').get('value') == ROOT:
                from test_configuration_root import body

                children = () if self.mode == 'absent_member' else (CHILD,)
                encoded = snapshot(ROOT, self.root, native.text_bytes(body(children=children)))
                element(element(root, 'snapshots'), 'data').text = encoded
                return 200, ET.tostring(root, encoding='utf-8')
            payload = {self.stream: b'Module'} if streams and self.mode != 'missing_stream' else {}
            body = b'Changed' if streams and self.mode == 'body_changed' else b'Object body'
            description = self.child if self.mode != 'wrong_hash' else docs(CHILD, ROOT, version=NEW, streams={self.stream: OLD})
            if self.mode == 'wrong_hash':
                description[0][5] = native.atom(3)
            if self.mode == 'incomplete':
                element(element(element(root, 'result'), 'missing'), 'value', CHILD)
            element(element(root, 'snapshots'), 'data').text = '\n' + snapshot(CHILD, description, body, payload) + '\n'
        elif method == 'DevDepot_devObjectsVersionEx':
            assert params.find(Q + 'verNum').get('value') == '-1'
            element(element(root, 'info'), 'file').text = snapshot(CHILD, self.child, b'Object body',
                                                                  {self.stream: b'Module'})
        else:
            raise AssertionError('Unexpected RPC')
        return 200, ET.tostring(root, encoding='utf-8')


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript is not installed')
class DirectObjectReadTests(unittest.TestCase):
    def test_reads_snapshot_and_discards_download_when_head_changes(self):
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateObjects', 'DevDepot_devObjectsVersionEx')
        for mode in ('success', 'race'):
            with self.subTest(mode=mode):
                fixture = Fixture('repository_race' if mode == 'race' else mode)
                with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                        'tcp', dict.fromkeys(methods, fixture.reply)) as (url, calls):
                    path = Path(tmp) / 'version.bin'
                    done = subprocess.run([OSCRIPT, str(PROJECT/'tests/check-direct-object-read.os'),
                                           url, str(path), mode], cwd=PROJECT, capture_output=True,
                                          env=dict(os.environ, CRS_IO_PYTHON=sys.executable), timeout=45)
                    self.assertEqual(done.returncode, 0,
                                     (done.stdout + done.stderr).decode('utf-8', errors='replace'))
                    if mode == 'race':
                        self.assertEqual(list(Path(tmp).iterdir()), [])
                        self.assertEqual([call.get('name') for _, call, _ in calls],
                                         ['DevDepot_depotInfo', 'DevDepot_latestVerID',
                                          'DevDepot_devObjectsVersionEx', 'DevDepot_latestVerID'])
                    else:
                        expected = snapshot(CHILD, fixture.child, b'Object body', {fixture.stream: b'Module'})
                        self.assertEqual(path.read_bytes(), base64.b64decode(expected))
                        stream_version = UUID(OLD).bytes_le.hex() + '00000000'
                        self.assertEqual(fixture.snapshots, [(NEW, '-1', '3', [(fixture.stream, 'a'*40)]),
                                                            (NEW, '-1', '3', []),
                                                            (NEW, '-1', '3', [(fixture.stream, stream_version)])])
                        requests = [call for _, call, _ in calls]
                        self.assertEqual(sum(call.get('name') == 'DevDepot_devObjectsVersionEx' for call in requests), 1)
                        first_update = next(call for call in requests if call.get('name') == 'DevDepot_updateObjects')
                        self.assertEqual(first_update.find(Q+'bind').get('bindID'), '99999999-9999-4999-8999-999999999999')


class RepositoryObjectTests(unittest.TestCase):
    def call(self, scheme, mode, operations, *, platform='8.5.1.1529', cache=None):
        fixture = Fixture(mode)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                scheme, dict.fromkeys(methods, fixture.reply)) as (url, calls), mock.patch.dict(
                os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            profile_options = {'cache_directory': str(cache)} if cache else {}
            config = protocol.connection_config(Path(tmp), url, **profile_options)
            if platform != '8.5.1.1529':
                profile = json.loads(config.read_text(encoding='utf-8'))
                profile['repositories']['lab']['platform'] = platform
                config.write_text(json.dumps(profile), encoding='utf-8')
            output = io.BytesIO()
            test_server = protocol.mcp.Server(protocol.mcp.CLIRunner(config, tmp), output)
            try:
                protocol.start(test_server)
                for num, (operation, args) in enumerate(operations, 2):
                    test_server.receive(protocol.request('tools/call', num, name='crs_' + operation,
                                                         arguments=dict(profile='lab', **args)))
            finally:
                test_server.pool.shutdown(wait=True)
            messages = [json.loads(line) for line in output.getvalue().splitlines()]
            replies = {row['id']: row['result']['structuredContent'] for row in messages if row['id'] != 1}
            actual_methods = [call.get('name') for _, call, _ in calls]
        return fixture, replies, actual_methods

    def test_root_template_without_graph_reads_only_root_body(self):
        for scheme,mode in [('http','success'),('tcp','no_root_id')]:
            with self.subTest(scheme=scheme):
                fixture,replies,calls=self.call(scheme,mode,[('objects_root_collections',{})])
                self.assertTrue(replies[2]['ok'],replies)
                result=replies[2]['result']
                self.assertEqual((result['object_id'],result['object_version'],result['repository_version']),(ROOT,1,NEW))
                self.assertEqual(result['plan']['collections']['Catalog'],dict(before=[CHILD],after=[CHILD]))
                self.assertEqual(fixture.snapshots,[(NEW,'-1','1',[])])
                self.assertCountEqual(fixture.requested_versions,[1,3])
                self.assertNotIn('DevDepot_updateInfo',calls)
                self.assertNotIn('DevDepot_devObjectsVersionEx',calls)

    def test_root_template_requires_current_identity_and_membership(self):
        for mode in ('wrong_root','repository_race','statistics_race','absent_member'):
            with self.subTest(mode=mode):
                _,replies,_=self.call('tcp',mode,[('objects_root_collections',{})])
                self.assertFalse(replies[2]['ok'],replies)
                self.assertNotIn('result',replies[2])

    def test_root_template_uses_only_same_generation_ownership_and_no_cached_cf(self):
        from crs_tools.cache import repository_cache
        from test_repository_cache import context

        with tempfile.TemporaryDirectory() as tmp:
            fixture=Fixture('success')
            _,objects,_=repository_cache.inventory(context({ROOT:fixture.root,CHILD:fixture.child}),compact=True)
            generation='b'*32
            directory=Path(tmp)/'generations'/generation
            directory.mkdir(parents=True)
            state=dict(schema=1,generation=generation,repository_id=OLD,root_id=ROOT,
                       platform='8.5.1.1529',repository_version=NEW,objects=objects)
            for case in ('match','foreign','stale','bad_hash','wrong_id','wrong_token','generation','wrong_platform',
                         'packed_match','packed_tail'):
                with self.subTest(case=case):
                    value=copy.deepcopy(state)
                    mode='extension' if case.startswith('packed_') else 'success'
                    if mode=='extension':
                        packed=Fixture(mode)
                        _,value['objects'],_=repository_cache.inventory(
                            context({ROOT:packed.root,CHILD:packed.child}),compact=True)
                        if case=='packed_tail':
                            token=value['objects'][ROOT]['local']
                            value['objects'][ROOT]['local']=token[:32]+'ff'*4
                    if case=='foreign':value['repository_id']=NEW
                    if case=='stale':value['repository_version']=OLD
                    if case=='wrong_id':value['root_id']=CHILD
                    if case=='wrong_token':value['objects'][ROOT]['local']=NEW
                    if case=='generation':value['generation']='a'*32
                    if case=='wrong_platform':value['platform']='8.3.27.1936'
                    raw=json.dumps(value).encode('utf-8')
                    (directory/'repository-state.json').write_bytes(raw)
                    checksum='a'*64 if case=='bad_hash' else repository_cache.digest(raw)
                    (Path(tmp)/'current.json').write_text(json.dumps(dict(generation=generation,state_sha256=checksum)))
                    fixture,replies,calls=self.call('tcp',mode,[('objects_root_collections',{})],cache=tmp)
                    self.assertTrue(replies[2]['ok'],replies)
                    self.assertEqual(replies[2]['result']['plan']['collections']['Catalog']['before'],[CHILD])
                    self.assertEqual(fixture.snapshots,[(NEW,'-1','1',[])])
                    self.assertEqual(3 in fixture.requested_versions,case not in ('match','packed_match'))
                    self.assertNotIn('DevDepot_updateInfo',calls)

    def test_search_describe_and_native_over_http_and_tcp(self):
        actions = [('objects_search', dict(query='Products', kind='Catalog', limit=1)),
                   ('objects_describe', dict(object_id=CHILD)),
                   ('objects_read', dict(object_id=CHILD, format='native'))]
        for scheme in ('http', 'tcp'):
            with self.subTest(scheme=scheme):
                fixture, replies, _ = self.call(scheme, 'success', actions)
                self.assertTrue(all(result['ok'] for result in replies.values()), replies)
                search = replies[2]['result']
                self.assertEqual((search['total'], search['next_offset']), (1, None))
                self.assertEqual(search['objects'][0]['full_name'], 'Catalog.Products')
                self.assertEqual({reply['result']['repository_version'] for reply in replies.values()}, {NEW})
                read = replies[4]['result']
                self.assertEqual(replies[3]['result']['description'], read['description'])
                self.assertEqual(read['description']['version'], 3)
                self.assertEqual({s['name']: s['after']['text'] for s in read['native']['streams']},
                                 {'$body': 'Object body', fixture.stream: 'Module'})
                self.assertEqual(fixture.snapshots, [(NEW, '-1', '3', []),
                    (NEW, '-1', '3', [(fixture.stream, UUID(OLD).bytes_le.hex() + '00000000')])])
                self.assertCountEqual(fixture.requested_versions, [1, 3, 3, 3])
                self.assertEqual(fixture.references, [[]] * 6)

    def test_8325_mcp_reads_text_numbers_in_statistics_descriptors_and_snapshot_requests(self):
        original = Fixture.reply
        numeric = {Q + key for key in ('verNum', 'selfVerNum', 'pos')}

        def reply_8325(fixture, call):
            self.assertEqual(call.get('version'), '8.3.25.1445')
            request = copy.deepcopy(call)
            for field in request.iter():
                if field.tag in numeric:
                    self.assertFalse(field.attrib)
                    self.assertRegex(field.text, r'^-?[0-9]+$')
                    field.set('value', field.text)
                    field.text = None
            status, data = original(fixture, request)
            response = ET.fromstring(data)
            for field in response.iter():
                if field.tag in numeric:
                    field.text = field.attrib.pop('value')
            return status, ET.tostring(response)

        with mock.patch.object(Fixture, 'reply', reply_8325):
            fixture, replies, _ = self.call('http', 'success', [
                ('objects_read', dict(object_id=CHILD, format='native'))], platform='8.3.25.1445')
        self.assertTrue(replies[2]['ok'], replies)
        self.assertEqual(replies[2]['result']['description']['version'], 3)
        self.assertEqual(fixture.snapshots[-1][:3], (NEW, '-1', '3'))
        self.assertEqual(len(fixture.snapshots[-1][3]), 1)

    def test_description_on_modern_platform_filters_statistics_without_loading_body(self):
        fixture, results, calls = self.call('tcp', 'success', [('objects_describe', dict(object_id=CHILD))],
                                            platform='8.5.4.1878')
        self.assertTrue(results[2]['ok'], results)
        self.assertEqual(fixture.references, [[CHILD], [CHILD]])
        self.assertNotIn('DevDepot_updateObjects', calls)
        self.assertEqual(fixture.requested_versions, [3])

    def test_compact_preparation_reads_descriptors_and_only_the_selected_body(self):
        fixture = Fixture('success')
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                'tcp', dict.fromkeys(methods, fixture.reply)) as (url, calls):
            session = RepositorySession(url, None, '8.5.1.1529', 'reader', '', 20)
            session.authenticate()
            result = RepositoryObjects(session, tmp).sources(dict(snapshot_ids=[CHILD], streams=[],
                include_context=False, include_inventory=True, expected_repository_version=NEW))
        self.assertEqual(result['inventory'].keys(), {ROOT, CHILD})
        self.assertEqual(result['snapshots'].keys(), {CHILD})
        self.assertNotIn('context', result)
        self.assertEqual(fixture.snapshots, [(NEW, '-1', '3', [])])
        self.assertNotIn('DevDepot_updateInfo', [call.get('name') for _, call, _ in calls])

    def test_pinned_descriptions_reuse_version_response_and_fetch_fresh_in_the_next_read(self):
        fixture=Fixture('success',shared_version=True)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic','DevDepot_versionObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                'tcp',dict.fromkeys(methods,fixture.reply)) as (url,_):
            session=RepositorySession(url,None,'8.3.27.1936','reader','',20)
            session.authenticate()
            repository=RepositoryObjects(session,tmp)
            for turn in (1,2):
                with repository.pinned_descriptions(NEW) as describe:
                    self.assertEqual(describe({CHILD})[CHILD]['parent_id'],ROOT)
                    self.assertEqual(describe({ROOT})[ROOT]['id'],ROOT)
                    self.assertEqual(describe({CHILD})[CHILD]['version'],1)
                    self.assertEqual(fixture.requested_versions,[1]*turn)
                self.assertEqual(fixture.stats,2*turn)
                self.assertFalse(list(Path(tmp).glob('descriptors-*')))

    def test_pinned_descriptions_keep_server_selection_on_modern_platform(self):
        fixture=Fixture('success',shared_version=True)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic','DevDepot_versionObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                'tcp',dict.fromkeys(methods,fixture.reply)) as (url,_):
            session=RepositorySession(url,None,'8.5.4.1878','reader','',20)
            session.authenticate()
            with RepositoryObjects(session,tmp).pinned_descriptions(NEW) as describe:
                self.assertEqual(describe({CHILD})[CHILD]['parent_id'],ROOT)
        self.assertEqual(fixture.references,[[CHILD],[CHILD]])
        self.assertEqual(fixture.requested_versions,[1])

    def test_pinned_descriptions_reject_changes_to_any_requested_uuid(self):
        class Cases:
            platform='8.3.27.1936'

        with tempfile.TemporaryDirectory() as tmp:
            repository=RepositoryObjects(Cases(),tmp)
            for before, after in (({ROOT:1},{ROOT:2}),({ROOT:1},{}),({}, {ROOT:1})):
                statistics=mock.patch.object(repository,'_statistics',side_effect=[before,after])
                descriptors=mock.patch.object(repository,'_descriptor_rows',
                    side_effect=lambda versions, **_: {oid: {'version': v} for oid,v in versions.items()})
                with self.subTest(before=before,after=after), statistics, descriptors:
                    with self.assertRaisesRegex(ValueError,'Object set or version changed'):
                        with repository.pinned_descriptions(NEW) as describe:
                            self.assertEqual(describe({ROOT},allow_missing=True).keys(),before.keys())

    def test_pinned_descriptions_reject_changed_repository_revision(self):
        fixture=Fixture('repository_race',shared_version=True)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic','DevDepot_versionObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                'tcp',dict.fromkeys(methods,fixture.reply)) as (url,_):
            session=RepositorySession(url,None,'8.3.27.1936','reader','',20)
            session.authenticate()
            repository=RepositoryObjects(session,tmp)
            self.assertEqual(session.version(),NEW)
            with self.assertRaisesRegex(ValueError,'Repository changed during object read'):
                with repository.pinned_descriptions(NEW) as describe:
                    self.assertEqual(describe({ROOT})[ROOT]['id'],ROOT)

    def test_revision6_uses_the_entire_object_and_stream_version(self):
        fixture,replies,_=self.call('tcp','extension',[('objects_read',dict(object_id=CHILD,format='native'))],
                                    platform='8.3.27.1936')
        self.assertTrue(replies[2]['ok'],replies)
        result=replies[2]['result']['native']['after']
        self.assertEqual(result['original'],'11'*20)
        self.assertEqual(result['local'],'22'*20)
        self.assertEqual(result['externals'][0]['version'],fixture.wire_stream)
        self.assertEqual(fixture.snapshots[-1][-1],[(fixture.stream,fixture.wire_stream)])

    def test_batched_readback_uses_complete_stream_tokens(self):
        edited = {oid: {oid+'.0': oid.encode()} for oid in (ROOT, CHILD)}
        retained = CHILD+'.1'
        unpacked_bodies = {ROOT: b'root body', CHILD: b'child body'}
        for revision, bad_tail in ((5, False), (6, False), (6, True)):
            with self.subTest(revision=revision, bad_tail=bad_tail):
                versions = {oid: {name: UUID(OLD).bytes_le.hex()+'00000000' if revision==5 else
                                  hashlib.sha1(native.compress(raw)).hexdigest() for name,raw in files.items()}
                            for oid,files in edited.items()}
                versions[CHILD][retained] = UUID(OLD).bytes_le.hex()+('abcd1234' if revision==6 else '00000000')
                objects = {oid: docs(oid, parent, streams=dict.fromkeys(versions[oid], OLD))
                           for oid,parent in ((ROOT,native.ZERO),(CHILD,ROOT))}
                descriptions = {oid: snapshot_descriptor(oid, row) for oid,row in objects.items()}

                def token(value):
                    return native.atom(base64.b64encode(bytes.fromhex(value)).decode('ascii'))

                if revision==6:
                    for oid,row in objects.items():
                        header=row[0]
                        header[0]=native.atom(6)
                        descriptions[oid].update(original='11'*20, local='22'*20)
                        header[7:9]=[token(descriptions[oid][key]) for key in ('original','local')]
                        header[11][2::2]=[token(value) for value in versions[oid].values()]

                requests=[]

                def reply(call):
                    if call.get('name')=='DevDepot_latestVerID':
                        return Fixture('success').reply(call)
                    params=call.find(Q+'params')
                    selected={}
                    payloads=[]
                    for row in params.find(Q+'changes'):
                        oid=row.find(Q+'first').get('value')
                        streams={entry.find(Q+'first').get('value'):entry.find(f'.//{Q}verID').get('value')
                                 for entry in row.find(f'{Q}second/{Q}externals')}
                        selected[oid]=streams
                        metadata=objects[oid]
                        if bad_tail and oid==CHILD and streams:
                            metadata=copy.deepcopy(metadata)
                            name=CHILD+'.0'
                            value=int(versions[CHILD][name],16)^1
                            metadata[0][11][2]=token(f'{value:040x}')
                        payloads.append(snapshot(oid, metadata, unpacked_bodies[oid],
                                                  {name:edited[oid][name] for name in streams}))
                    requests.append(selected)
                    response=ET.Element(Q+'call_return')
                    element(element(response,'snapshots'),'data').text=joined_snapshots(payloads)
                    return 200, ET.tostring(response,encoding='utf-8')

                proofs=[dict(id=oid, body_sha256=hashlib.sha256(body).hexdigest(),
                             streams=[dict(name=name,sha256=hashlib.sha256(raw).hexdigest())
                                      for name,raw in edited[oid].items()])
                        for oid,body in unpacked_bodies.items()]
                proofs[1]['streams'].append(dict(name=retained,version=versions[CHILD][retained]))
                packet=dict(verification=proofs)
                if revision==6:
                    packet['source_metadata_revision']=6
                methods=dict.fromkeys(('DevDepot_latestVerID','DevDepot_updateObjects'),reply)
                with tempfile.TemporaryDirectory() as work, protocol.repository_socket('tcp',methods) as (url,_):
                    repo=RepositoryObjects(RepositorySession(url,None,'8.3.27.1936','fixture','',20),work)
                    if bad_tail:
                        with self.assertRaisesRegex(ValueError,'Snapshot batch streams differ'):
                            commit_inspection.verify_native_readback(repo,packet,NEW,descriptions)
                    else:
                        commit_inspection.verify_native_readback(repo,packet,NEW,descriptions)
                    stream_request={oid:{name:versions[oid][name] for name in edited[oid]} for oid in edited}
                    self.assertEqual(requests,[{ROOT:{},CHILD:{}},stream_request])

    def test_repeated_snapshot_reads_in_one_session_use_independent_files(self):
        fixture = Fixture('success')
        methods = ('DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, protocol.repository_socket(
                'tcp', dict.fromkeys(methods, fixture.reply)) as (url, _):
            repo = RepositoryObjects(RepositorySession(url, None, '8.5.1.1529', 'fixture', '', 20), tmp)
            description = repo.descriptions({CHILD})[CHILD]
            first = repo.read_snapshot(description, NEW, with_streams=False)
            complete = repo.read_snapshot(description, NEW, with_streams=True)
            self.assertNotEqual(first.payloads.path, complete.payloads.path)
            self.assertEqual(len(list(Path(tmp).glob('*-body.bin'))), 1)
            self.assertEqual(external_data.extract_many(first, {CHILD}, partial_externals=True)[CHILD]['externals'], [])
            self.assertEqual([row['name'] for row in external_data.extract_many(complete, {CHILD})[CHILD]['externals']], [fixture.stream])

    def test_read_rejects_changes_and_invalid_snapshots(self):
        for mode, count in (('repository_race', 2), ('statistics_race', 0), ('statistics_rejected', 0),
                            ('missing_stream', 2), ('body_changed', 2), ('wrong_hash', 1), ('incomplete', 1),
                            ('extension_wrong_tail', 1)):
            with self.subTest(mode=mode):
                fixture, results, calls = self.call('tcp', mode,
                    [('objects_read', dict(object_id=CHILD, format='native'))])
                self.assertFalse(results[2]['ok'], results)
                self.assertEqual(results[2]['error']['code'], 'backend_error')
                self.assertNotIn('result', results[2])
                self.assertEqual(calls.count('DevDepot_updateObjects'), count)
                self.assertNotIn('DevDepot_devObjectsVersionEx', calls)


if __name__ == '__main__':
    unittest.main()
