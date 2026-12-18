"""Historical reads preserve requested stream versions and reject incomplete replies."""
import base64
from hashlib import sha256
import os
import socket
import socketserver
import subprocess
import sys
import threading
from tempfile import TemporaryDirectory
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as E
from test_version_labels import ROOT, OSCRIPT, Q, END
from test_object_changes_api import objects
from test_repository_cache import docs, joined_snapshots, snapshot, CHILD, ROOT as OWNER, OLD, NEW
from crs_tools.formats import native_metadata as s
sys.path.insert(0, str(ROOT/'src'))
from crs_tools.agent import cli


class HistoricalSelectionTests(unittest.TestCase):
    def test_descriptors_resolve_tombstones_in_one_pass(self):
        from crs_tools.build.repository_history import History

        present = dict(id=CHILD, deleted=False)
        history = History(SimpleNamespace(platform='8.5.1.1529'), Path('.'))
        with mock.patch.object(history, 'objects', side_effect=[
                [dict(id=OWNER, deleted=True)], [present]]) as read:
            self.assertEqual(history.descriptions_at({OWNER, CHILD}, 3, [4, 3, 2, 1], cache=False),
                             {CHILD: present})
        self.assertEqual(read.call_args_list, [mock.call(3, cache=False), mock.call(2, cache=False)])
        tombstone = dict(id=OWNER, deleted=True)
        with mock.patch.object(history, 'objects', return_value=[tombstone]):
            self.assertEqual(history.descriptions_at({OWNER}, 3, [3, 2], include_deleted=True),
                             {OWNER: tombstone})

    def test_restore_rejects_changes_outside_exact_historical_selection(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        body = b'Historical text'
        digest = sha256(body).hexdigest()
        source = dict(objects=[dict(object_id=oid, files={oid+'.bsl': digest}) for oid in (OWNER, CHILD)])
        files = {oid+'.bsl': body for oid in (OWNER, CHILD)}
        compiled = dict(has_changes=True, changed_ids=[CHILD], target_files=files,
                        review=dict(changed_files=[CHILD+'.bsl']))
        with TemporaryDirectory() as work:
            directory = Path(work)
            for name in files:
                (directory/name).write_bytes(body)
            agent_object.verify_restore(compiled, directory, source, {OWNER, CHILD})
            for extra in (dict(changed_ids=[CHILD, NEW]), dict(new_ids=[NEW]), dict(removed_ids=[OWNER]),
                          dict(target_files={CHILD+'.bsl': body}),
                          dict(target_files=dict(files, **{OWNER+'.bsl': b'Different'})),
                          dict(review=dict(changed_files=[NEW+'.bsl']))):
                with self.subTest(extra=extra), self.assertRaises(HistoricalRestoreError):
                    agent_object.verify_restore(dict(compiled, **extra), directory, source, {OWNER, CHILD})

    def test_restore_fails_if_a_historical_inventory_change_was_not_applied(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        raw = b'Historical file'
        source = dict(files={'Added.bsl': sha256(raw).hexdigest()},
                      file_inventory=dict(added=['Added.bsl'],removed=['Later.bsl']))
        compiled = dict(has_changes=True, changed_ids=[CHILD], target_files={'Added.bsl': raw},
                        source_files={'Later.bsl': b'Source content'},
                        review=dict(changed_files=['Added.bsl'],deleted_files=['Later.bsl']))
        with TemporaryDirectory() as work:
            directory = Path(work)
            (directory/'Added.bsl').write_bytes(raw)
            agent_object.verify_restore(compiled, directory, source, {CHILD})
            for invalid in (
                dict(review=dict(changed_files=['Added.bsl'])),
                dict(review=dict(deleted_files=['Later.bsl'])),
                dict(source_files={}),
                dict(source_files=dict(compiled['source_files'], **{'Added.bsl': b'Already present'})),
                dict(target_files=dict(compiled['target_files'], **{'Later.bsl': b'Still present'})),
            ):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(HistoricalRestoreError, 'did not apply'):
                    agent_object.verify_restore(dict(compiled, **invalid), directory, source, {CHILD})

    def test_restore_checks_retained_stream_in_the_prepared_packet(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        raw = b'Historical file'
        digest = sha256(raw).hexdigest()
        key = CHILD+'.1c'
        version = str(uuid.uuid4())
        owner_body = sha256(b'owner body').hexdigest()
        retained = dict(name=key,version=(uuid.UUID(version).bytes_le+bytes(4)).hex())
        source = dict(files={'Changed.bsl': digest},retained_streams={
            key:dict(owner_id=CHILD,version=version,sha256=digest,owner_body_sha256=owner_body)})
        proof = dict(id=CHILD,body_sha256=owner_body,streams=[retained])
        compiled = dict(has_changes=True,changed_ids=[CHILD],target_files={'Changed.bsl': raw},
                        review=dict(changed_files=['Changed.bsl']),verification=[proof])
        with TemporaryDirectory() as work:
            directory = Path(work)
            (directory/'Changed.bsl').write_bytes(raw)
            agent_object.verify_restore(compiled,directory,source,{CHILD})
            for invalid in (
                dict(proof,body_sha256=digest),
                dict(proof,streams=[]),
                dict(proof,streams=[dict(name=key,sha256=digest)]),
                dict(proof,streams=[dict(retained,version='ff'*20)]),
            ):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(HistoricalRestoreError,'did not retain'):
                    agent_object.verify_restore(dict(compiled,verification=[invalid]),directory,source,{CHILD})

    def test_subtree_restore_checks_exact_removals_and_native_collection_order(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        raw = b'Historical file'
        cls, remaining = str(uuid.uuid4()), str(uuid.uuid4())
        removed_path = 'Catalogs/Items/Forms/Later.xml'
        groups = {cls:[CHILD,remaining]}
        source = dict(objects=[dict(object_id=OWNER,files={'Owner.xml':sha256(raw).hexdigest()})],
                      subtree=dict(recreated_ids=[CHILD],removed_objects={NEW:dict(path=removed_path)},
                                   child_collections={OWNER:dict(before={cls:[remaining,NEW]},after=groups)}))
        proof = dict(id=OWNER,children={cls:[remaining,CHILD]},native_children=groups)
        compiled = dict(has_changes=True,changed_ids=[OWNER],new_ids=[CHILD],removed_ids=[NEW],
                        target_files={'Owner.xml':raw},source_files={removed_path:raw},verification=[proof],
                        review=dict(changed_files=['Owner.xml'],deleted_files=[removed_path]))
        with TemporaryDirectory() as work:
            directory = Path(work)
            (directory/'Owner.xml').write_bytes(raw)
            selected = {OWNER,CHILD,remaining}
            agent_object.verify_restore(compiled,directory,source,selected)
            for invalid in (
                dict(removed_ids=[NEW,remaining]),
                dict(verification=[dict(proof,native_children={cls:[remaining,CHILD]})]),
                dict(source_files={}),
                dict(review=dict(changed_files=['Owner.xml'],deleted_files=['Catalogs/Unrelated.xml'])),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(HistoricalRestoreError):
                    agent_object.verify_restore(dict(compiled,**invalid),directory,source,selected)

    def test_recreation_requires_exact_new_uuids_and_registration_owners(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        raw = b'Verified file'
        digest = sha256(raw).hexdigest()
        source = dict(objects=[dict(object_id=CHILD, files={'Child.bsl': digest})],
                      registration_owners=[dict(object_id=OWNER, file='Owner.bsl', after_sha256=digest)])
        files = {'Child.bsl': raw, 'Owner.bsl': raw}
        compiled = dict(has_changes=True, changed_ids=[OWNER], new_ids=[CHILD], target_files=files,
                        review=dict(changed_files=list(files)))
        with TemporaryDirectory() as work:
            directory = Path(work)
            for name in files:
                (directory/name).write_bytes(raw)
            agent_object.verify_restore(compiled, directory, source, {CHILD})
            for extra in (dict(new_ids=[]), dict(new_ids=[CHILD, NEW]), dict(changed_ids=[]),
                          dict(changed_ids=[OWNER, NEW]), dict(removed_ids=[NEW])):
                with self.subTest(extra=extra), self.assertRaises(HistoricalRestoreError):
                    agent_object.verify_restore(dict(compiled, **extra), directory, source, {CHILD})
            (directory/'Child.bsl').write_bytes(b'Replaced')
            with self.assertRaisesRegex(HistoricalRestoreError, 'Child.bsl'):
                agent_object.verify_restore(compiled, directory, source, {CHILD})

    def test_recreate_adds_only_canonical_named_children(self):
        from crs_tools.agent.history_recreate import register_children
        from crs_tools.agent.history_entries import HistoricalRestoreError
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import partial_structure

        q = partial_structure.export.Q
        catalog = 'Catalogs/Items.xml'
        raw = (f'<MetaDataObject xmlns="{q[1:-1]}"><Catalog uuid="{OWNER}"><Properties><Name>Items</Name>'
               '</Properties><ChildObjects><Form>ExistingA</Form><Form>ExistingB</Form></ChildObjects>'
               '</Catalog></MetaDataObject>').encode()
        form_class = metadata_identifiers.class_id('CatalogForm')
        addition = ('Form', 'Restored', form_class, 'Catalogs/Items/Forms/Restored.xml')
        updated = E.fromstring(register_children(catalog, raw, OWNER, [addition]))[0]
        self.assertEqual(updated.findtext(q+'Properties/'+q+'Name'), 'Items')
        self.assertEqual([node.text for node in updated.find(q+'ChildObjects')], ['ExistingA', 'ExistingB', 'Restored'])
        for conflict in (('Form', 'existinga', form_class, 'Catalogs/Items/Forms/existinga.xml'),
                         (*addition[:3], 'Catalogs/Renamed/Forms/Restored.xml')):
            with self.subTest(conflict=conflict), self.assertRaises(HistoricalRestoreError):
                register_children(catalog, raw, OWNER, [conflict])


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


class PythonPreparationSourceTests(unittest.TestCase):
    def test_addressed_batch_pins_bodies_and_stream_and_checks_both_ends(self):
        another=str(uuid.uuid4());repository_id=str(uuid.uuid4());name=CHILD+'.0'
        descriptions={CHILD:docs(CHILD,OWNER,streams={name:OLD,CHILD+'.1':NEW}),another:docs(another,OWNER)}
        objects_xml=E.fromstring(objects([(oid,'Object',42,False) for oid in descriptions]))
        for row,description in zip(objects_xml.findall('.//'+Q+'info'),descriptions.values()):
            description[0][5]=description[0][6]=s.atom(42)
            row.find(Q+'classID').set('value',s.val(description[0][2]))
            row.find(Q+'parentID').set('value',s.val(description[0][3]))
            row.find(Q+'ownerID').set('value',s.ZERO)
            for key in ('original','local'):
                row.find(Q+key).set('value',uuid.UUID(OLD).bytes_le.hex()+'00000000')

        for mode in ('success','before','after','incomplete','different_body'):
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
                        values=[]
                        for row in params.find(Q+'changes'):
                            oid=row.find(Q+'first').get('value')
                            externals=row.find(Q+'second/'+Q+'externals')
                            requested={entry.find(Q+'first').get('value') for entry in externals}
                            if requested:
                                test.assertEqual((oid,requested),(CHILD,{stream}))
                                test.assertEqual(externals.find('.//'+Q+'verID').get('value'),uuid.UUID(OLD).bytes_le.hex()+'00000000')
                            reads.append((oid,requested))
                            payloads={key:b'historical module' for key in requested}
                            body=b'bad' if mode=='different_body' and requested else b'body'
                            values.append(snapshot(oid,descriptions[oid],body,payloads))
                        if mode=='incomplete':values=values[:1]
                        E.SubElement(E.SubElement(response,Q+'snapshots'),Q+'data').text=joined_snapshots(values)
                    else:raise AssertionError('Unexpected RPC '+method)
                    body=b'\xef\xbb\xbf'+E.tostring(response)
                    self.request.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(body)).encode()+body+END)
                except BaseException as error:errors.append(error)

        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            port=server.server_address[1]
            config=dict(platform='8.5.1.1529',
                        url=f'tcp://127.0.0.1:{port}/Repo',repository='Repo',username='test',
                        password_env='CRS_HISTORICAL_BATCH_SYNTHETIC',operation_timeout_seconds=40)
            request=dict(schema=1,action='partial.sources',profile='fixture',params=dict(snapshot_ids=list(descriptions),
                         streams=[dict(owner_id=CHILD,name=stream)],include_context=False,expected_repository_version=NEW))
            try:
                with mock.patch.dict(os.environ,CRS_HISTORICAL_BATCH_SYNTHETIC='synthetic'):
                    if mode in ('success','incomplete'):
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
            self.assertEqual(calls.count('DevDepot_latestVerID'),1 if mode=='different_body' else 2)
            self.assertEqual(calls.count('DevDepot_devObjectsStatistic'),2)
            self.assertEqual(calls.count('DevDepot_versionObjects'),1)
            self.assertEqual(len(reads),5 if mode=='incomplete' else 3)
            self.assertEqual({oid for oid,streams in reads if not streams},descriptions.keys())
            self.assertEqual([row for row in reads if row[1]],[(CHILD,{stream})])
            self.assertEqual(calls.count('DevDepot_updateObjects'),4 if mode=='incomplete' else 2)
