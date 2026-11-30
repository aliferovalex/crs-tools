"""Scoped description/state snapshots retain absence and concurrent-change guards."""
import os
from pathlib import Path
import socketserver
import subprocess
import sys
import threading
import unittest
from xml.etree import ElementTree as E
from test_version_labels import OSCRIPT, ROOT, Q, END
from test_commit_executor import PARENT,ITEM,NEW,REPO,USER,ZERO,row

@unittest.skipUnless(OSCRIPT,'OneScript not installed')
class ObjectSnapshotTests(unittest.TestCase):
    def run_case(self,fault='none'):
        rows=[row(PARENT,'Configuration','Root',ZERO),row(ITEM,'Constant','Item',PARENT),
              row(NEW,'Constant','Extra',PARENT),row(USER,'Constant','Unselected',PARENT)]
        calls=[];errors=[];state={'stats':0}
        def value(parent,name,value):E.SubElement(parent,Q+name,{'value':str(value).lower() if isinstance(value,bool) else str(value)})
        class Handler(socketserver.BaseRequestHandler):
            def handle(inner):
                try:
                    inner.request.settimeout(15);inner.request.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                    while not raw.endswith(END):
                        part=inner.request.recv(65536)
                        if not part:raise AssertionError('Incomplete request')
                        raw+=part
                    method=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4]).get('name');calls.append(method)
                    root=E.Element(Q+'call_return')
                    if method=='DevDepot_depotInfo':value(root,'ok',True)
                    elif method=='DevDepot_latestVerID':value(root,'verID',REPO)
                    elif method=='DevDepot_devObjectsStatistic':
                        state['stats']+=1;group=E.SubElement(root,Q+'statMap')
                        for r in rows:
                            if r['id']==ITEM and fault in ('missing','appeared') and (fault=='missing' or state['stats']==1):continue
                            item=E.SubElement(group,Q+'value');value(item,'first',r['id']);info=E.SubElement(item,Q+'second')
                            value(info,'verNum',8 if fault=='race' and state['stats']==2 and r['id']==ITEM else 7)
                            value(info,'revised',True);value(info,'revisorID',USER);value(info,'reviseDate','2026-01-01T00:00:00')
                    elif method=='DevDepot_versionObjects':
                        group=E.SubElement(root,Q+'objects')
                        for r in rows:
                            item=E.SubElement(group,Q+'value');value(item,'first',r['id']);info=E.SubElement(E.SubElement(item,Q+'second'),Q+'info')
                            identity=E.SubElement(info,Q+'_super');value(identity,'id',r['id']);value(identity,'classID',r['class_id'])
                            for key,field in [('name','name'),('pos','pos'),('verNum','version'),('selfVerNum','version'),('parentID','parent_id'),('ownerID','owner_id')]:value(info,key,r[field])
                            versions=E.SubElement(info,Q+'version');value(versions,'original',r['original']);value(versions,'local',r['local']);value(info,'removed',False)
                    else:raise AssertionError('Unexpected RPC '+method)
                    data=E.tostring(root,encoding='utf-8');inner.request.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data+END)
                except Exception as exc:errors.append(repr(exc))
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                done=subprocess.run([OSCRIPT,str(ROOT/'tests/check-object-snapshot.os'),f'tcp://127.0.0.1:{server.server_address[1]}/Repo',fault],
                                    env=dict(os.environ,CRS_IO_PYTHON=sys.executable),capture_output=True,timeout=60)
            finally:server.shutdown();worker.join()
        self.assertEqual(done.returncode,0,(done.stdout+done.stderr).decode('utf-8',errors='replace'))
        self.assertEqual(errors,[])
        self.assertEqual(calls.count('DevDepot_versionObjects'),1)
        self.assertEqual(calls.count('DevDepot_devObjectsStatistic'),2)
        self.assertTrue(all(name in ('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_versionObjects','DevDepot_devObjectsStatistic') for name in calls))

    def test_selects_descriptions_and_additional_states_without_unrelated_rows(self):self.run_case()
    def test_missing_sources_remain_visible_as_missing(self):self.run_case('missing')
    def test_version_race_rejects_snapshot(self):self.run_case('race')
    def test_source_appearing_during_read_rejects_snapshot(self):self.run_case('appeared')
