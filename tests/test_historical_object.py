"""Historical reads preserve requested stream versions and reject incomplete replies."""
import base64
import os
import socket
import socketserver
import subprocess
import sys
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as E
from test_version_labels import ROOT, OSCRIPT, Q, END
from test_object_changes_api import objects
from test_repository_cache import docs, snapshot, CHILD, ROOT as OWNER, OLD, NEW
import native_metadata as s
import agent_cli as cli


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript unavailable')
class HistoricalObjectTests(unittest.TestCase):
    def run_case(self, mode):
        name = CHILD+'.0'
        description = docs(CHILD, OWNER, streams={name: OLD})
        description[0][5] = s.atom(42); description[0][6] = s.atom(12)
        if mode == 'hash': description[0][7] = s.atom(NEW)
        initial = snapshot(CHILD, description, b'body')
        complete = snapshot(CHILD, description, b'body', {name: b'historical module'})
        descriptors = E.fromstring(objects([(CHILD, 'Object', 42, False)]))
        info = descriptors.find('.//'+Q+'info')
        info.find(Q+'classID').set('value', s.val(description[0][2]))
        info.find(Q+'selfVerNum').set('value', '12')
        for key in ('original', 'local'):
            info.find(Q+key).set('value', uuid.UUID(OLD).bytes_le.hex()+'00000000')
        def payload(encoded):
            root = E.Element(Q+'call_return'); snapshots = E.SubElement(root, Q+'snapshots')
            E.SubElement(snapshots, Q+'data').text = encoded
            return E.tostring(root)
        auth = b'<crs:call_return xmlns:crs="http://v8.1c.ru/8.2/crs"><crs:ok value="true"/></crs:call_return>'
        latest = ('<crs:call_return xmlns:crs="http://v8.1c.ru/8.2/crs"><crs:verID value="'+NEW+'"/></crs:call_return>').encode()
        replies = [('DevDepot_depotInfo', auth), ('DevDepot_versionObjects', E.tostring(descriptors)),
                   ('DevDepot_latestVerID', latest), ('DevDepot_updateObjects', payload(initial))]
        if mode != 'hash': replies.append(('DevDepot_updateObjects', payload(initial if mode == 'missing' else complete)))
        failures = []; reads = []
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0)); listener.listen(); listener.settimeout(15)
            def serve():
                try:
                    for method, reply in replies:
                        connection, _ = listener.accept()
                        with connection:
                            connection.settimeout(15); connection.sendall(bytes.fromhex('53f5c61a7b')); request = b''
                            while not request.endswith(END):
                                part = connection.recv(65536)
                                if not part: raise AssertionError('Truncated RPC')
                                request += part
                            call = E.fromstring(request.split(b'\r\n\r\n', 1)[1][:-4])
                            if call.get('name') != method: raise AssertionError('Unexpected RPC')
                            if method == 'DevDepot_updateObjects':
                                params = call.find(Q+'params'); changes = params.find(Q+'changes/'+Q+'value/'+Q+'second')
                                self.assertEqual(params.find(Q+'clientVerID').get('value'), NEW)
                                self.assertEqual(changes.find(Q+'_super/'+Q+'verNum').get('value'), '42')
                                self.assertEqual(changes.find(Q+'_super/'+Q+'selfVerNum').get('value'), '12')
                                requested = params.find(Q+'requested/'+Q+'value/'+Q+'second')
                                self.assertEqual(requested.find(Q+'verNum').get('value'), '-1')
                                external = changes.find(Q+'externals')
                                if reads:
                                    self.assertEqual(external.find(Q+'value/'+Q+'first').get('value'), name)
                                    self.assertEqual(external.find('.//'+Q+'verID').get('value'), uuid.UUID(OLD).bytes_le.hex()+'00000000')
                                else: self.assertEqual(len(external), 0)
                                reads.append(method)
                            raw = b'\xef\xbb\xbf'+reply
                            connection.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(raw)).encode()+raw+END)
                            connection.recv(1)
                except BaseException as error: failures.append(error)
            worker = threading.Thread(target=serve, daemon=True); worker.start()
            result = subprocess.run([OSCRIPT, str(ROOT/'tests/check-historical-object.os'),
                                     'tcp://127.0.0.1:'+str(listener.getsockname()[1]), sys.executable, mode],
                                    cwd=ROOT, capture_output=True, timeout=40)
            worker.join(16)
        self.assertFalse(worker.is_alive()); self.assertEqual(failures, [])
        self.assertEqual(result.returncode, 0, (result.stdout+result.stderr).decode('utf-8', errors='replace'))
        self.assertEqual(len(reads), 1 if mode == 'hash' else 2)

    def test_historical_streams_are_requested_with_their_own_versions(self): self.run_case('success')
    def test_missing_historical_stream_is_rejected(self): self.run_case('missing')
    def test_hash_mismatch_is_rejected_before_external_read(self): self.run_case('hash')

    def test_addressed_batch_pins_bodies_and_stream_and_checks_both_ends(self):
        another=str(uuid.uuid4());repository_id=str(uuid.uuid4());name=CHILD+'.0'
        descriptions={CHILD:docs(CHILD,OWNER,streams={name:OLD}),another:docs(another,OWNER)}
        objects_xml=E.fromstring(objects([(oid,'Object',42,False) for oid in descriptions]))
        for row,description in zip(objects_xml.findall('.//'+Q+'info'),descriptions.values()):
            description[0][5]=description[0][6]=s.atom(42)
            row.find(Q+'classID').set('value',s.val(description[0][2]))
            row.find(Q+'ownerID').set('value',s.ZERO)
            for key in ('original','local'):
                row.find(Q+key).set('value',uuid.UUID(OLD).bytes_le.hex()+'00000000')

        for mode in ('success','before','after'):
            with self.subTest(mode=mode):
                self.run_addressed_batch(mode,repository_id,descriptions,objects_xml,name)

    def run_addressed_batch(self,mode,repository_id,descriptions,objects_xml,stream):
        calls=[];reads=[];errors=[]
        test=self

        def value(parent,field,text):
            return E.SubElement(parent,Q+field,value=text)

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    self.request.settimeout(15)
                    self.request.sendall(bytes.fromhex('53f5c61a7b'))
                    raw=b''
                    while not raw.endswith(END):
                        part=self.request.recv(65536)
                        if not part:raise AssertionError('Truncated RPC')
                        raw+=part
                    call=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4])
                    method=call.get('name');calls.append(method)
                    response=E.Element(Q+'call_return')
                    if method=='DevDepot_depotInfo':
                        value(response,'ok','true')
                        value(E.SubElement(E.SubElement(response,Q+'info'),Q+'info'),'depotID',repository_id)
                    elif method=='DevDepot_latestVerID':
                        advanced=mode=='before' or mode=='after' and len(reads)==3
                        value(response,'verID',OLD if advanced else NEW)
                    elif method=='DevDepot_devObjectsStatistic':
                        records=E.SubElement(response,Q+'statMap')
                        for oid in descriptions:
                            row=E.SubElement(records,Q+'value');value(row,'first',oid);summary=E.SubElement(row,Q+'second')
                            for key,data in dict(verNum='42',revised='false',revisorID=s.ZERO,reviseDate='2026-01-01T00:00:00').items():
                                value(summary,key,data)
                    elif method=='DevDepot_versionObjects':
                        response=objects_xml
                    elif method=='DevDepot_updateObjects':
                        params=call.find(Q+'params')
                        test.assertEqual(params.find(Q+'clientVerID').get('value'),NEW)
                        row=params.find(Q+'changes/'+Q+'value')
                        oid=row.find(Q+'first').get('value')
                        externals=row.find(Q+'second/'+Q+'externals')
                        requested={entry.find(Q+'first').get('value') for entry in externals}
                        if requested:
                            test.assertEqual((oid,requested),(CHILD,{stream}))
                            test.assertEqual(externals.find('.//'+Q+'verID').get('value'),uuid.UUID(OLD).bytes_le.hex()+'00000000')
                        reads.append((oid,requested))
                        payloads={key:b'historical module' for key in requested}
                        E.SubElement(E.SubElement(response,Q+'snapshots'),Q+'data').text=snapshot(oid,descriptions[oid],b'body',payloads)
                    else:raise AssertionError('Unexpected RPC '+method)
                    body=b'\xef\xbb\xbf'+E.tostring(response)
                    self.request.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(body)).encode()+body+END)
                except BaseException as error:errors.append(error)

        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            port=server.server_address[1]
            config=dict(oscript=OSCRIPT,python=sys.executable,module_path=str(ROOT/'oscript_modules'),platform='8.5.1.1529',
                        url=f'tcp://127.0.0.1:{port}/Repo',repository='Repo',username='test',
                        password_env='CRS_HISTORICAL_BATCH_SYNTHETIC',operation_timeout_seconds=40)
            request=dict(schema=1,action='partial.sources',profile='fixture',params=dict(snapshot_ids=list(descriptions),
                         streams=[dict(owner_id=CHILD,name=stream)],include_context=False,expected_repository_version=NEW))
            try:
                with mock.patch.dict(os.environ,CRS_HISTORICAL_BATCH_SYNTHETIC='synthetic'):
                    if mode=='success':
                        result=cli.backend(request,config)
                        self.assertEqual(result['repository_version'],NEW)
                        self.assertEqual(result['repository_version_after'],NEW)
                        self.assertEqual(result['repository_id'],repository_id)
                        self.assertEqual(set(result['snapshots']),descriptions.keys())
                        for oid,description in descriptions.items():
                            payloads={stream:b'historical module'} if oid==CHILD else {}
                            self.assertEqual(s.decode_storage(result['snapshots'][oid]),
                                             s.decode_storage(snapshot(oid,description,b'body',payloads)))
                    else:
                        with self.assertRaises(cli.CLIError):cli.backend(request,config)
            finally:
                server.shutdown();worker.join()

        self.assertFalse(errors,errors)
        if mode=='before':
            self.assertEqual(calls,['DevDepot_depotInfo','DevDepot_latestVerID'])
        else:
            self.assertEqual(calls.count('DevDepot_latestVerID'),4)
            self.assertEqual(calls.count('DevDepot_devObjectsStatistic'),2)
            self.assertEqual(calls.count('DevDepot_versionObjects'),1)
            self.assertEqual(len(reads),3)
            self.assertEqual({oid for oid,streams in reads if not streams},descriptions.keys())
            self.assertEqual([row for row in reads if row[1]],[(CHILD,{stream})])
            begin=calls.index('DevDepot_updateObjects')
            self.assertEqual(calls[begin:begin+3],['DevDepot_updateObjects']*3)
