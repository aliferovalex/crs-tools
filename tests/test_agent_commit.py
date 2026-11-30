"""Reviewed immutable packets and actual OneScript commits to loopback only."""
import base64
import copy
import json
import os
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
import unittest
import uuid
from unittest import mock
from xml.etree import ElementTree as E

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'src'/'Сериализация')]
import agent_cli as cli
import commit_artifacts as api
import native_metadata as s
import test_module_commit as module_tests
from test_repository_cache import snapshot,CHILD,OLD,REPO,NEW
from test_version_labels import OSCRIPT,Q,END
from test_label_write import history_response

USER='77777777-7777-4777-8777-777777777777'
ZERO=str(uuid.UUID(int=0))


def artifact(folder,url='tcp://127.0.0.1:1/test'):
    case=module_tests.ModuleCommitTests();case.setUp()
    try:
        compiled={}
        def overlay(compiler,*args):
            reply=case.overlay(compiler,*args);compiled.update(module_tests.ibcmd_backend.read_fragment(args[3]));return reply
        result=case.prepare(overlay=overlay)
        original=case.request['source']
        source=dict(original,version=original['version_number'],own_version=original['self_version_number'],deleted=False)
        result=dict(result,version_code='Synthetic version',version_code_resolved=True)
        packet={k:result[k] for k in ('repository_version','repository','platform','version_code','version_code_resolved',
                                     'changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')}
        for row in packet['descriptions']+packet['requested']:row.update(version=0,own_version=0,deleted=False)
        folder.mkdir();(folder/'packet.bin').write_bytes(base64.b64decode(result['data']))
        api.save(dict(directory=str(folder),binding=dict(url=url,repository='test',platform='8.5.1.1529',repository_id=REPO),
                      sources=[source],packet=packet))
        (folder/'review.json').write_text(json.dumps(dict(has_changes=True,diff=result['review']['diff'])),encoding='utf-8')
        result.update(fixture_streams=dict(case.streams,**{case.name:compiled[case.name]}),fixture_body=case.body,fixture_saved=case.saved)
        return source,result
    finally:case.doCleanups()


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.folder=Path(self.tmp.name)
        self.prepared=self.folder/'prepared';self.source,self.native=artifact(self.prepared)
        self.config=dict(url='tcp://127.0.0.1:1/test',repository='test',platform='8.5.1.1529',username='test',state_directory=str(self.folder/'state'))
        self.probe=dict(repository_id=REPO,user_id=USER,configuration_version='Synthetic version',captures=[],ready=True,conflicts=[])

    def plan(self,**kwargs):return api.make_plan(dict(prepared_directory=str(self.prepared),comment='Synthetic commit',**kwargs),self.config,lambda *_:self.probe)
    def execute(self,plan,runner):return api.execute(dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256'],execute=True),self.config,runner)

    def test_partial_promotion_is_an_explicit_sealed_plan_effect(self):
        data=api.artifact(self.prepared)
        data['baseline_update']=dict(kind='partial-baseline-update',cache_directory=str(self.folder/'cache'),
            receipt_id='a'*32,receipt_sha256='b'*64,executable='compiler',python=sys.executable)
        api.seal(self.prepared/'prepared.json',data)
        result=self.plan();effect=result['plan']['baseline_effect']
        self.assertEqual(effect,dict(updated=False,update_planned=True,receipt_id='a'*32,preserve_working_files=True))
        data['baseline_update']['workspace_policy']='update_clean_unselected_files'
        api.seal(self.prepared/'prepared.json',data)
        self.assertEqual(self.plan()['plan']['baseline_effect'],dict(updated=False,update_planned=True,receipt_id='a'*32,
            workspace_policy='update_clean_unselected_files',preserve_local_edits=True))
        previous=self.plan()['plan_sha256'];data['baseline_update']['refresh_representations']=True
        api.seal(self.prepared/'prepared.json',data);structural=self.plan()
        self.assertTrue(structural['plan']['baseline_effect']['refresh_representations'])
        self.assertNotEqual(previous,structural['plan_sha256'])
        data['baseline_update']['refresh_representations']='true';api.seal(self.prepared/'prepared.json',data)
        with self.assertRaisesRegex(api.CommitError,'representation refresh'):self.plan()
        data['baseline_update']['refresh_representations']=True
        data['baseline_update']['receipt_sha256']='invalid'
        api.seal(self.prepared/'prepared.json',data)
        with self.assertRaisesRegex(api.CommitError,'SHA256'):self.plan()

    def test_exact_approval_and_packet_review_metadata_tamper_prevent_backend_calls(self):
        for name in ('plan','packet.bin','review.json','prepared.json'):
            with self.subTest(name=name):
                plan=self.plan();path=Path(plan['plan_file']) if name=='plan' else self.prepared/name
                original=path.read_bytes();path.write_bytes(original+b' ');runner=mock.Mock()
                try:
                    with self.assertRaises(api.CommitError):self.execute(plan,runner)
                    runner.assert_not_called()
                finally:path.write_bytes(original)

    def test_execute_required_and_same_packet_under_another_plan_cannot_resend(self):
        plan=self.plan();runner=mock.Mock(return_value=dict(committed=True,outcome_unknown=False))
        with self.assertRaisesRegex(api.CommitError,'execute'):
            api.execute(dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256']),self.config,runner)
        result=self.execute(plan,runner);self.assertFalse(result['already_executed'])
        self.assertTrue(self.execute(plan,runner)['already_executed']);self.assertEqual(runner.call_count,1)
        with self.assertRaisesRegex(api.CommitError,'already has'):self.execute(self.plan(),runner)
        self.assertEqual(runner.call_count,1)

    def test_lost_process_and_recorded_unknown_outcomes_never_resend(self):
        plan=self.plan();runner=mock.Mock(side_effect=RuntimeError('lost process'))
        with self.assertRaises(RuntimeError):self.execute(plan,runner)
        with self.assertRaises(api.CommitError) as raised:self.execute(plan,runner)
        self.assertEqual(raised.exception.code,'outcome_unknown');self.assertEqual(runner.call_count,1)

    def test_status_keeps_local_evidence_when_prepared_files_have_disappeared(self):
        plan=self.plan();self.execute(plan,lambda *_:dict(committed=True,outcome_unknown=False))
        (self.prepared/'packet.bin').unlink();runner=mock.Mock()
        result=api.status(dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256']),self.config,runner)
        self.assertTrue(result['result']['committed']);self.assertIn('observation_error',result);runner.assert_not_called()

    def test_status_reconciles_a_label_by_the_confirmed_version_without_writing(self):
        plan=self.plan(label='#STATUS')
        self.execute(plan,lambda *_:dict(committed=True,outcome_unknown=False,version=2,fully_completed=False))
        row=dict(name='#STATUS',comment='Synthetic commit',version=2)
        runner=mock.Mock(return_value=dict(version_labels=[row],commit_comment='Synthetic commit'))
        status=api.status(dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256']),self.config,runner)
        self.assertTrue(status['label_observed_verified'])
        self.assertTrue(status['commit_comment_verified'])
        self.assertEqual(runner.call_args.args[0],'commit.inspect')
        self.assertEqual(runner.call_args.args[1]['label_version'],2)

    def test_jira_comment_label_and_conflicts_are_reviewed(self):
        plan=api.make_plan(dict(prepared_directory=str(self.prepared),comment='#DEMO-42: Synthetic change'),self.config,lambda *_:self.probe)
        self.assertEqual(plan['plan']['label'],dict(name='#DEMO-42',comment='#DEMO-42: Synthetic change',status='planned',existing=[]))
        with self.assertRaises(api.CommitError):api.make_plan(dict(prepared_directory=str(self.prepared),comment='DEMO-42: Missing hash'),self.config,lambda *_:self.probe)
        self.probe.update(ready=False,conflicts=[CHILD]);runner=mock.Mock()
        with self.assertRaises(api.CommitError):self.execute(self.plan(),runner)
        runner.assert_not_called()

    def test_partial_baseline_effect_is_validated_and_included_in_approval(self):
        data=api.unseal(self.prepared/'prepared.json')
        data['partial_basis']=dict(baseline_id='a'*32,cache_directory=str(self.folder/'cache'),refresh_required=True)
        api.validate(data);api.seal(self.prepared/'prepared.json',data)
        plan=self.plan()['plan']
        self.assertEqual(plan['baseline_effect'],dict(updated=False,refresh_required=True,baseline_id='a'*32))
        for field,value in [('refresh_required',False),('baseline_id','bad'),('cache_directory','relative')]:
            wrong=copy.deepcopy(data);wrong['partial_basis'][field]=value
            with self.subTest(field=field),self.assertRaises(api.CommitError):api.validate(wrong)


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(),'OneScript unavailable')
class LoopbackCommitTests(unittest.TestCase):
    def run_case(self,fault='',owned=False,with_label=False,legacy_label=False,partial=False,legacy_hashes=False,relation_proof=False):
        calls=[];errors=[];state=dict(commits=0,captured=owned,captures=0,releases=0)
        labels={1:('#CRS-MCP','Previous version label')} if with_label else {}
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);prepared=work/'prepared'
            source,native=artifact(prepared)
            after=dict(source,**native['descriptions'][0]);after.update(version=2,own_version=2,deleted=False)
            streams=native['fixture_streams'];body=native['fixture_body'];saved=copy.deepcopy(native['fixture_saved'])
            if legacy_hashes:native['verification'][0]['streams']=[dict(name=key,sha256=api.digest(raw)) for key,raw in streams.items()]
            saved[0][5]=saved[0][6]=s.atom(2)
            saved[0][7]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(after['original'])[:16]))
            saved[0][8]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(after['local'])[:16]))
            if relation_proof:
                saved[0][14]=[s.atom(1),s.atom(REPO),s.atom(1)]
                native['verification'][0]['relations']={REPO:1}
            external_versions={row['name']:row['version'] for row in native['externals']}
            for i in range(1,len(saved[0][11]),2):
                version=external_versions[s.val(saved[0][11][i])]
                saved[0][11][i+1]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(version)[:16]))
            hashes={row['name'] for row in native['verification'][0]['streams'] if 'sha256' in row}
            readback_requests=[]
            test=self
            class Handler(socketserver.BaseRequestHandler):
                def handle(inner):
                    try:
                        inner.request.settimeout(10);inner.request.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                        while not raw.endswith(END):
                            part=inner.request.recv(65536)
                            if not part:raise AssertionError('Truncated request')
                            raw+=part
                        request=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4]);method=request.get('name');calls.append(method)
                        params=request.find(Q+'params');root=E.Element(Q+'call_return')
                        def value(node,key,v):return E.SubElement(node,Q+key,value=str(v).lower() if isinstance(v,bool) else str(v))
                        if method=='DevDepot_depotInfo':
                            value(E.SubElement(E.SubElement(root,Q+'info'),Q+'info'),'depotID',REPO)
                        elif method=='UserManager_depotUserByName':
                            user=E.SubElement(root,Q+'user');info=E.SubElement(user,Q+'info')
                            for k,v in dict(id=USER,name='test',password='synthetic',rights='1').items():value(info,k,v)
                            value(user,'online',False);value(user,'removed',False)
                        elif method=='DevDepot_latestVerID':value(root,'verID',NEW if state['commits'] else OLD)
                        elif method=='DevDepot_devObjectsStatistic':
                            r=after if state['commits'] else source;group=E.SubElement(root,Q+'statMap')
                            item=E.SubElement(group,Q+'value');value(item,'first',CHILD);info=E.SubElement(item,Q+'second')
                            for k,v in dict(verNum=r['version'],revised=state['captured'],revisorID=USER if state['captured'] else ZERO,reviseDate='2026-01-01T00:00:00').items():value(info,k,v)
                        elif method=='DevDepot_versionObjects':
                            r=after if state['commits'] else source;group=E.SubElement(root,Q+'objects')
                            item=E.SubElement(group,Q+'value');value(item,'first',CHILD);info=E.SubElement(E.SubElement(item,Q+'second'),Q+'info')
                            ident=E.SubElement(info,Q+'_super');value(ident,'id',CHILD);value(ident,'classID',r['class_id'])
                            for k,f in [('name','name'),('pos','pos'),('verNum','version'),('selfVerNum','own_version'),('parentID','parent_id'),('ownerID','owner_id')]:value(info,k,r[f])
                            versions=E.SubElement(info,Q+'version');value(versions,'original',r['original']);value(versions,'local',r['local']);value(info,'removed',False)
                        elif method=='DevDepot_reviseDevObjects':
                            capture=params.find(Q+'revise').get('value')=='true';state['captured']=capture;state['captures' if capture else 'releases']+=1
                            E.SubElement(root,Q+'exc');result=E.SubElement(root,Q+'result');E.SubElement(result,Q+'unprocessed')
                            value(E.SubElement(E.SubElement(result,Q+'requested'),Q+'value'),'first',CHILD)
                        elif method=='DevDepot_commitObjects':
                            state['commits']+=1
                            test.assertEqual(params.find(Q+'code').get('value'),'Synthetic version')
                            test.assertEqual(params.find(Q+'comment').text,'Synthetic commit')
                            test.assertEqual(params.find(Q+'clientVerID').get('value'),OLD)
                            if fault=='lost_reply':return
                            E.SubElement(root,Q+'exc');result=E.SubElement(root,Q+'result');E.SubElement(result,Q+'unprocessed')
                        elif method=='DevDepot_updateObjects':
                            externals=params.find(Q+'changes/'+Q+'value/'+Q+'second/'+Q+'externals')
                            requested={node.find(Q+'first').get('value') for node in externals}
                            if requested:
                                test.assertEqual(requested,hashes)
                                for node in externals:
                                    name=node.find(Q+'first').get('value')
                                    test.assertEqual(node.find('.//'+Q+'verID').get('value'),external_versions[name])
                            readback_requests.append(requested)
                            raw_body=body if fault!='readback' else b'{1,"wrong"}'
                            result=snapshot(CHILD,saved,raw_body,{key:streams[key] for key in requested})
                            E.SubElement(E.SubElement(root,Q+'snapshots'),Q+'data').text=result
                        elif method=='DevDepot_devDepotVersions':
                            root=history_response([1,2,3] if state['commits'] else [1],labels,params.find(Q+'filter/'+Q+'onlyLabels').get('value')=='true')
                            for row in root.find(Q+'versions'):
                                if row.find(Q+'first').get('value')=='2':row.find(Q+'second/'+Q+'info/'+Q+'comment').text='Synthetic commit'
                        elif method=='DevDepot_createVersionLabel':
                            test.assertEqual(params.find(Q+'verNum').get('value'),'2')
                            label=params.find(Q+'label');test.assertEqual(label.find(Q+'verNum').get('value'),'2')
                            test.assertEqual(label.find(Q+'name').get('value'),'#CRS-MCP')
                            test.assertEqual(label.find(Q+'comment').text,'Synthetic commit')
                            labels[2]=('#CRS-MCP','Synthetic commit')
                            if fault=='label_lost':return
                        else:raise AssertionError('Unexpected RPC '+str(method))
                        response=b'\xef\xbb\xbf'+E.tostring(root,encoding='utf-8')
                        inner.request.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(response)).encode()+response+END);inner.request.recv(1)
                    except BaseException as exc:errors.append(exc)
            class Server(socketserver.ThreadingTCPServer):allow_reuse_address=True;daemon_threads=True
            with Server(('127.0.0.1',0),Handler) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    url='tcp://127.0.0.1:'+str(server.server_address[1])+'/test'
                    data=api.unseal(prepared/'prepared.json');data['binding']['url']=url
                    if legacy_hashes or relation_proof:data['packet']['verification']=native['verification']
                    if partial:data['partial_basis']=dict(baseline_id='a'*32,cache_directory=str(work/'cache'),refresh_required=True)
                    api.seal(prepared/'prepared.json',data)
                    config=dict(url=url,repository='test',platform='8.5.1.1529',username='test',password_env='CRS_COMMIT_SYNTHETIC',
                                state_directory=str(work/'state'),oscript=OSCRIPT,python=sys.executable,module_path=str(ROOT/'oscript_modules'),operation_timeout_seconds=120)
                    def run(action,params):
                        try:return cli.backend(dict(schema=1,action=action,profile='lab',params=params),config)
                        except cli.CLIError as exc:raise AssertionError((exc.code,calls,errors)) from exc
                    with mock.patch.dict(os.environ,CRS_COMMIT_SYNTHETIC=''):
                        params=dict(prepared_directory=str(prepared),comment='Synthetic commit')
                        if with_label:params['label']='#CRS-MCP'
                        plan=api.make_plan(params,config,run)
                        if legacy_label:
                            saved_plan=api.unseal(plan['plan_file']);saved_plan['label']=dict(name='#CRS-MCP',status='not_supported')
                            plan['plan_sha256']=api.seal(plan['plan_file'],saved_plan)
                        self.assertTrue(plan['plan']['ready'],plan)
                        args=dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256'],execute=True)
                        if fault=='lost_reply':
                            with self.assertRaises(api.CommitError) as raised:api.execute(args,config,run)
                            self.assertEqual(raised.exception.code,'outcome_unknown')
                            with self.assertRaises(api.CommitError):api.execute(args,config,run)
                        else:
                            result=api.execute(args,config,run)
                            self.assertTrue(result['committed'],result)
                            self.assertEqual(result['version'],2)
                            self.assertEqual(result['readback_verified'],fault!='readback',result)
                            self.assertEqual(result['fully_completed'],not partial and not legacy_label and fault not in ('readback','label_lost'),result)
                            if partial:
                                self.assertFalse(result['baseline_updated']);self.assertEqual(result['phase'],'baseline_refresh_required')
                            if with_label:
                                expected='not_supported' if legacy_label else 'outcome_unknown' if fault=='label_lost' else 'verified'
                                self.assertEqual(result['label']['status'],expected,result)
                                if fault!='label_lost' and not legacy_label:self.assertEqual(result['label']['observed']['version'],2)
                            self.assertTrue(api.execute(args,config,run)['already_executed'])
                        status=api.status(dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256']),config,run)
                        self.assertTrue(status['attempted']);self.assertIn('journal',status)
                        if with_label and not legacy_label:self.assertEqual(status['label_attempt']['status'],'sending' if fault=='label_lost' else 'verified')
                        if legacy_label:self.assertNotIn('label_attempt',status)
                finally:server.shutdown();thread.join()
            self.assertEqual(errors,[])
            self.assertEqual(state['commits'],1)
            self.assertEqual(state['captures'],0 if owned else 1)
            self.assertEqual(state['releases'],0 if owned or fault in ('readback','lost_reply') else 1)
            self.assertEqual(state['captured'],bool(owned or fault in ('readback','lost_reply')))
            if fault!='lost_reply':
                self.assertEqual(readback_requests,[set(),hashes])
                if legacy_hashes:self.assertEqual(hashes,streams.keys())
                else:self.assertLess(hashes,streams.keys())
            if with_label:
                self.assertEqual(calls.count('DevDepot_createVersionLabel'),0 if legacy_label else 1)
                self.assertEqual(labels[1],('#CRS-MCP','Previous version label'))
            return calls

    def test_capture_commit_native_readback_release_and_idempotent_result(self):self.run_case()
    def test_prepared_legacy_hashes_still_verify_every_stream(self):self.run_case(legacy_hashes=True)

    def test_prepared_uuid_relation_readback_preserves_the_proof(self):self.run_case(relation_proof=True)
    def test_partial_basis_is_reported_as_refresh_required_without_repeating_put(self):self.run_case(partial=True)
    def test_preexisting_own_capture_is_preserved(self):self.run_case(owned=True)
    def test_lost_put_reply_retains_capture_and_never_resends(self):self.run_case('lost_reply')
    def test_readback_mismatch_reports_committed_but_incomplete(self):self.run_case('readback')
    def test_label_targets_committed_version_and_preserves_previous_same_name(self):self.run_case(with_label=True)
    def test_lost_label_reply_keeps_commit_confirmed_and_never_resends(self):self.run_case('label_lost',with_label=True)
    def test_old_approved_plan_does_not_gain_an_unapproved_label_write(self):self.run_case(with_label=True,legacy_label=True)


if __name__=='__main__':unittest.main()
