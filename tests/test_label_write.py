"""Native createVersionLabel: concrete target, no replacement or write retry."""
import copy
from pathlib import Path
import socketserver
import subprocess
import threading
import unittest
from xml.etree import ElementTree as E
from test_version_labels import ROOT,OSCRIPT,Q,END

USER='77777777-7777-4777-8777-777777777777'
COMMENT='Label & "quoted"'


def history_response(numbers,labels,only_labels=False):
    result=E.Element(Q+'call_return');versions=E.SubElement(result,Q+'versions')
    template=E.parse(ROOT/'tests/fixtures/version_history.xml').getroot().find(Q+'versions')[0]
    for number in numbers:
        if only_labels and not labels.get(number):continue
        row=copy.deepcopy(template);row.find(Q+'first').set('value',str(number))
        info=row.find(Q+'second/'+Q+'info');info.find(Q+'verNum').set('value',str(number))
        if number in labels:
            name,comment=labels[number];label=E.SubElement(row.find(Q+'second'),Q+'label')
            for key,value in dict(verNum=number,name=name,userID=USER,date='2026-11-12T00:00:00').items():E.SubElement(label,Q+key,value=str(value))
            E.SubElement(label,Q+'comment').text=comment
        versions.append(row)
    return result


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(),'OneScript unavailable')
class LabelWriteTests(unittest.TestCase):
    def run_case(self,mode):
        # Same name on another version is allowed and must remain untouched.
        labels={1:('#CRS-TEST','Older label')};calls=[];errors=[]
        if mode=='same':labels[2]=('#CRS-TEST',COMMENT)
        if mode=='occupied':labels[2]=('#OTHER','Do not replace')
        numbers=[1,3] if mode=='missing' else [1,2,3]
        class Handler(socketserver.BaseRequestHandler):
            def handle(inner):
                try:
                    inner.request.settimeout(5);inner.request.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                    while not raw.endswith(END):
                        part=inner.request.recv(65536)
                        if not part:raise ValueError('Truncated RPC')
                        raw+=part
                    call=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4]);name=call.get('name');calls.append(name);params=call.find(Q+'params')
                    root=E.Element(Q+'call_return')
                    if name=='DevDepot_depotInfo':E.SubElement(root,Q+'ok',value='true')
                    elif name=='DevDepot_devDepotVersions':
                        # Return multiple versions intentionally: local target
                        # validation remains mandatory regardless of filtering.
                        root=history_response(numbers,labels,params.find(Q+'filter/'+Q+'onlyLabels').get('value')=='true')
                        if mode=='commit_comment':
                            for entry in root.find(Q+'versions'):entry.find(Q+'second/'+Q+'info/'+Q+'comment').text='Unexpected commit comment'
                        if mode=='malformed':root=E.Element(Q+'call_return')
                    elif name=='DevDepot_createVersionLabel':
                        native=E.parse(ROOT/'tests/fixtures/version_label_create.xml').getroot().find(Q+'params')
                        self.assertEqual([row.tag for row in params],[row.tag for row in native])
                        self.assertEqual([row.tag for row in params.find(Q+'label')],[row.tag for row in native.find(Q+'label')])
                        self.assertEqual(params.find(Q+'verNum').get('value'),'2')
                        label=params.find(Q+'label');self.assertEqual(label.find(Q+'verNum').get('value'),'2')
                        self.assertEqual(label.find(Q+'userID').get('value'),'00000000-0000-0000-0000-000000000000')
                        self.assertEqual(label.find(Q+'date').get('value'),'0001-01-01T00:00:00')
                        self.assertEqual(label.find(Q+'name').get('value'),'#CRS-TEST')
                        self.assertEqual(label.find(Q+'comment').text,COMMENT)
                        labels[2]=('#CRS-TEST','Wrong comment' if mode=='readback' else COMMENT)
                        if mode=='lost_reply':return
                    else:raise ValueError('Unexpected RPC '+str(name))
                    body=E.tostring(root,encoding='utf-8')
                    inner.request.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(body)).encode()+body+END);inner.request.recv(1)
                except BaseException as error:errors.append(error)
        class Server(socketserver.ThreadingTCPServer):allow_reuse_address=True;daemon_threads=True
        with Server(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:done=subprocess.run([OSCRIPT,str(ROOT/'tests/check-label-write.os'),'tcp://127.0.0.1:'+str(server.server_address[1])+'/test',mode],cwd=ROOT,capture_output=True,timeout=25)
            finally:server.shutdown();worker.join()
        self.assertEqual(errors,[])
        self.assertEqual(done.returncode,0,(done.stdout+done.stderr).decode('utf-8',errors='replace'))
        self.assertEqual(calls.count('DevDepot_createVersionLabel'),0 if mode in ('same','occupied','missing','malformed','commit_comment') else 1)
        self.assertEqual(labels[1],('#CRS-TEST','Older label'))
        if mode=='occupied':self.assertEqual(labels[2],('#OTHER','Do not replace'))

    def test_concrete_version_wins_over_latest_and_duplicate_name_is_preserved(self):self.run_case('success')
    def test_existing_exact_label_does_not_write(self):self.run_case('same')
    def test_occupied_version_does_not_replace_its_label(self):self.run_case('occupied')
    def test_missing_version_does_not_write(self):self.run_case('missing')
    def test_malformed_history_does_not_look_like_an_empty_slot(self):self.run_case('malformed')
    def test_lost_reply_never_retries(self):self.run_case('lost_reply')
    def test_readback_mismatch_never_retries(self):self.run_case('readback')
    def test_commit_comment_mismatch_prevents_label_write(self):self.run_case('commit_comment')


if __name__=='__main__':unittest.main()
