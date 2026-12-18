"""Capture/release use whole-response validation and preserve 8.5.1 capture counters."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from xml.etree import ElementTree as E
from test_version_labels import OSCRIPT,ROOT,Q,END
from test_commit_executor import PARENT,ITEM,NEW,USER,ZERO,row


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(),'OneScript not installed')
class ClientCaptureTests(unittest.TestCase):
    def run_case(self,operation='cycle',fault='none',python=True,platform='8.5.1.1529',*,driver_root=ROOT,unrelated_rows=0):
        calls=[];errors=[];state=dict(captured=operation=='release' and fault!='free',writes=[],stats=0,filtered=0,max_response_bytes=0)
        # Optional large synthetic map is also used by the private latency probe.
        unrelated=b''.join(('<value xmlns="'+Q[1:-1]+'"><first value="'+str(uuid.UUID(int=i+1))+'"/><second><verNum value="7"/><revised value="false"/><revisorID value="'+ZERO+'"/><reviseDate value="2026-01-01T00:00:00"/></second></value>').encode() for i in range(unrelated_rows))
        source=row(ITEM,'Constant','Item',PARENT)
        error_contains={'stale':'устарело','other_owner':'другим пользователем','replaced':'изменился перед отменой',
                        'capture_owner':'не подтвердил захват','release_retained':'не подтвердил отмену'}
        def value(parent,name,v):return E.SubElement(parent,Q+name,{'value':str(v).lower() if isinstance(v,bool) else str(v)})
        class Handler(socketserver.BaseRequestHandler):
            def handle(inner):
                try:
                    inner.request.settimeout(15);inner.request.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                    while not raw.endswith(END):
                        part=inner.request.recv(65536)
                        if not part:raise AssertionError('Truncated request')
                        raw+=part
                    request=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4]);method=request.get('name');params=request.find(Q+'params');calls.append(method)
                    root=E.Element(Q+'call_return')
                    if method=='DevDepot_depotInfo':value(root,'ok',True)
                    elif method=='UserManager_depotUserByName':
                        user=E.SubElement(root,Q+'user');info=E.SubElement(user,Q+'info')
                        for k,v in dict(id=USER,name='test',password='synthetic',rights='1').items():value(info,k,v)
                        value(user,'online',False);value(user,'removed',False)
                    elif method=='DevDepot_devObjectsStatistic':
                        state['stats']+=1;filtered=bool(list(params.find(Q+'objRefs')))
                        if filtered:state['filtered']+=1
                        group=E.SubElement(root,Q+'statMap')
                        number='3.5' if filtered and fault=='counter' else 31 if filtered and platform=='8.5.1.1529' else 8 if fault=='stale' else 7
                        owner=NEW if fault=='other_owner' or fault=='replaced' and state['stats']==2 or fault=='capture_owner' and state['writes'] else USER
                        if fault!='missing' and not (fault=='missing_counter' and filtered):
                            item=E.SubElement(group,Q+'value');value(item,'first',ITEM);info=E.SubElement(item,Q+'second')
                            for k,v in dict(verNum=number,revised=state['captured'],revisorID=owner if state['captured'] else ZERO,reviseDate='2026-01-01T00:00:00').items():value(info,k,v)
                            if fault=='duplicate':group.append(E.fromstring(E.tostring(item)))
                        if fault=='tail':E.SubElement(root,Q+'exception').text=base64.b64encode(b'synthetic error').decode()
                    elif method=='DevDepot_reviseDevObjects':
                        capture=params.find(Q+'revise').get('value')=='true'
                        obj=params.find(Q+'objects').find(Q+'value').find(Q+'second')
                        actual=int(obj.find(Q+'verNum').get('value'))
                        expected=7 if capture or platform!='8.5.1.1529' else 31
                        if actual!=expected:raise AssertionError('Wrong capture version: '+str(actual))
                        state['writes'].append(capture)
                        state['captured']=capture or fault=='release_retained'
                        if fault=='lost':return
                        E.SubElement(root,Q+'exc');result=E.SubElement(root,Q+'result');E.SubElement(result,Q+'unprocessed')
                        value(E.SubElement(E.SubElement(result,Q+'requested'),Q+'value'),'first',ITEM)
                    else:raise AssertionError('Unexpected RPC '+method)
                    data=E.tostring(root,encoding='utf-8')
                    if method=='DevDepot_devObjectsStatistic' and not filtered and unrelated:
                        data=re.sub(rb'(</(?:\w+:)?statMap>)',lambda m:unrelated+m[0],data)
                    state['max_response_bytes']=max(state['max_response_bytes'],len(data))
                    inner.request.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data+END)
                except Exception as exc:errors.append(repr(exc))
        class Server(socketserver.ThreadingTCPServer):daemon_threads=True
        with tempfile.TemporaryDirectory() as folder,Server(('127.0.0.1',0),Handler) as server:
            config=Path(folder)/'input.json';config.write_text(json.dumps(dict(source=source,operation=operation,platform=platform,
                                                     expect_error=fault not in ('none','free'),error_contains=error_contains.get(fault,''))),encoding='utf-8')
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            env=dict(os.environ)
            if python:env['CRS_IO_PYTHON']=sys.executable
            else:env.pop('CRS_IO_PYTHON',None)
            started=time.monotonic()
            try:done=subprocess.run([OSCRIPT,str(driver_root/'tests/check-client-capture.os'),f'tcp://127.0.0.1:{server.server_address[1]}/Repo',str(config)],env=env,capture_output=True,timeout=180 if unrelated_rows else 60)
            finally:server.shutdown();worker.join()
        self.assertEqual(errors,[])
        self.assertEqual(done.returncode,0,(done.stdout+done.stderr).decode('utf-8',errors='replace'))
        writes=[] if fault in ('stale','other_owner','replaced','tail','missing','duplicate','counter','missing_counter','free') else [True] if operation=='capture' else [False] if operation=='release' else [True,False]
        self.assertEqual(state['writes'],writes)
        if fault=='none':
            self.assertFalse(state['captured'])
            self.assertEqual(state['stats'],5 if platform=='8.5.1.1529' else 4)
        if fault=='free':
            self.assertFalse(state['captured']);self.assertEqual(state['stats'],1)
        return dict(state,elapsed_seconds=round(time.monotonic()-started,2),rpc_count=len(calls))

    def test_file_capture_release_keep_distinct_content_and_capture_versions(self):self.run_case()
    def test_transport_uses_python_from_path_by_default(self):self.run_case(python=False)
    def test_newer_profile_does_not_request_851_capture_counter(self):self.run_case(platform='8.5.4.1878')
    def test_stale_missing_duplicate_and_tail_error_prevent_capture(self):
        for fault in ('stale','missing','duplicate','tail'):
            with self.subTest(fault=fault):self.run_case('capture',fault)
    def test_other_user_and_replaced_capture_cannot_be_released(self):
        for fault in ('other_owner','replaced','counter','missing_counter'):
            with self.subTest(fault=fault):self.run_case('release',fault)
    def test_capture_confirmation_requires_current_user(self):self.run_case('capture','capture_owner')
    def test_release_confirmation_requires_free_state(self):self.run_case('release','release_retained')
    def test_lost_capture_reply_is_never_retried(self):self.run_case('capture','lost')
    def test_lost_release_reply_is_never_retried(self):self.run_case('release','lost')
    def test_onescript_works_without_legacy_python_launchers(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / 'Проект OneScript'
            shutil.copytree(ROOT / 'src', project / 'src',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            shutil.copyfile(ROOT / 'lib.config', project / 'lib.config')
            for name in ('tools/crs_onescript.py', 'tests/check-client-capture.os', 'tests/oscript.cfg'):
                target = project / name
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            self.assertFalse((project / 'src' / 'Сериализация').exists())
            self.run_case('release', 'free', driver_root=project)

    def test_free_object_release_is_read_only(self):self.run_case('release','free')
