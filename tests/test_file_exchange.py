"""File-backed version responses: framing, streaming base64 and policy boundaries."""
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.repository import external_data
from crs_tools.formats import native_storage_file
from crs_tools.repository import file_exchange as exchange
from crs_tools.formats import native_metadata as s
from crs_tools.formats.native_storage_file import FileStorage,write
from crs_tools.runtime import resource_limits as limits
from test_repository_cache import CHILD,ROOT,OLD,docs,snapshot


class FileExchangeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.binary=base64.b64decode(snapshot(CHILD,docs(CHILD,ROOT,streams={CHILD+'.0':OLD}),b'body',{CHILD+'.0':b'data'}))
        self.xml=self.work/'response.xml';self.output=self.work/'result.bin'

    def xml_bytes(self,data=None,tail=''):
        return ('<crs:call_return xmlns:crs="'+exchange.NS+'"><crs:result><crs:file>'+base64.b64encode(self.binary if data is None else data).decode()+'</crs:file></crs:result>'+tail+'</crs:call_return>').encode()

    def test_onescript_entry_points_match_package_outside_the_project(self):
        storage = base64.b64encode(self.binary).decode()
        script = Path(__file__).resolve().parents[1] / 'tools' / 'crs_onescript.py'
        cases = [
            ('file_exchange', exchange.run, dict(mode='tcp-parameters', url='tcp://localhost:1542/Test')),
            ('file_exchange', exchange.run, dict(mode='tcp-header', header='invalid')),
            ('external_data', external_data.from_request, dict(storage=storage, object_id=CHILD)),
            ('external_data', external_data.from_request, dict(storage=storage, object_id=ROOT)),
        ]
        for number, (name, handler, request) in enumerate(cases):
            with self.subTest(script=name, case=number):
                source = self.work / 'params.json'
                output = self.work / f'result-{number}.json'
                source.write_text(json.dumps(request), encoding='utf-8-sig')
                try:
                    expected = dict(ok=True, **handler(request))
                except ValueError as error:
                    expected = dict(ok=False, error=str(error))
                self.assertEqual(expected['ok'], number in (0, 2))
                subprocess.run([sys.executable, '-E', '-s', '-B', str(script), name,
                                str(source), str(output)], cwd=self.work, check=True, timeout=30)
                self.assertEqual(json.loads(output.read_text(encoding='utf-8')), expected)

    def test_rpc_trace_identifies_oversized_response_without_reading_body_or_secrets(self):
        request=self.work/'request.xml';trace=self.work/'trace.jsonl'
        request.write_text('<crs:call xmlns:crs="'+exchange.NS+'" name="DevDepot_updateObjects" alias="private-alias"><crs:auth user="private-user" password="private-hash"/><crs:data>private-body</crs:data></crs:call>')
        errors=[]
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(1)
            def serve():
                try:
                    conn,_=listener.accept()
                    with conn:
                        conn.settimeout(5);conn.sendall(bytes.fromhex('53f5c61a7b'));data=b''
                        while not data.endswith(exchange.END):data+=conn.recv(65536)
                        conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2087878948\r\n\r\n')
                except BaseException as error:errors.append(error)
            worker=threading.Thread(target=serve,daemon=True);worker.start()
            with limits.scope(dict(message_bytes=256*1024*1024)),mock.patch.dict(os.environ,CRS_RPC_TRACE=str(trace)),self.assertRaisesRegex(ValueError,'RPC DevDepot_updateObjects: Response Content-Length 2087878948'):
                exchange.receive('tcp://127.0.0.1:'+str(listener.getsockname()[1]),request,self.output)
            worker.join(5)
        self.assertEqual(errors,[]);self.assertFalse(self.output.exists())
        row=json.loads(trace.read_text());self.assertEqual(row['rpc'],'DevDepot_updateObjects')
        self.assertEqual(row['content_length'],2087878948);self.assertEqual(row['received_bytes'],0)
        self.assertEqual(row['outcome'],'failed');self.assertNotIn('private-',trace.read_text())

    def test_trace_groups_success_and_failure_with_utc_times_without_secrets(self):
        from datetime import datetime, timedelta
        import io
        path=self.work/'trace.jsonl'
        response=mock.Mock(status=200)
        response.getheaders.return_value=[('Content-Length','6')]
        response.getheader.side_effect=lambda name,default=None:default
        response.read.side_effect=io.BytesIO(b'secret').read
        with mock.patch.dict(os.environ,CRS_RPC_TRACE=str(path)), \
                mock.patch.object(exchange.http.client,'HTTPConnection') as connection:
            connection.return_value.getresponse.side_effect=[response,OSError('secret error')]
            args=('http://localhost/secret','DevDepot_depotInfo',b'secret request',lambda _:None)
            exchange.receive_rpc(*args,timeout=5)
            with self.assertRaises(OSError):
                exchange.receive_rpc(*args,timeout=5)
        text=path.read_text()
        self.assertNotIn('secret',text)
        good,bad=map(json.loads,text.splitlines())
        self.assertEqual(good['run_id'],bad['run_id'])
        self.assertRegex(good['run_id'],r'^[0-9a-f]{32}$')
        for row,outcome,size in ((good,'received',6),(bad,'failed',0)):
            self.assertEqual((row['outcome'],row['received_bytes']),(outcome,size))
            self.assertGreaterEqual(row['elapsed_ms'],0)
            start,end=(datetime.fromisoformat(row[k]) for k in ('started_at','finished_at'))
            self.assertEqual(start.utcoffset(),timedelta())
            self.assertEqual(end.utcoffset(),timedelta())
            self.assertLessEqual(start,end)

    def test_trace_failure_never_masks_transport_result_and_ignores_payload(self):
        path=self.work/'request.xml';path.write_bytes(('<crs:call xmlns:crs="'+exchange.NS+'" name="DevDepot_latestVerID"><not-xml').encode())
        self.assertEqual(exchange.request_method(path),'DevDepot_latestVerID')
        with mock.patch.dict(os.environ,CRS_RPC_TRACE=str(self.work/'missing/trace.jsonl')):
            exchange.trace_rpc(dict(rpc='DevDepot_latestVerID',outcome='received'))

    def test_streaming_decode_matches_bytes_and_accepts_split_base64_quads(self):
        self.xml.write_bytes(self.xml_bytes())
        with mock.patch.object(exchange,'CHUNK',7):result=exchange.extract_version(self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),self.binary)
        self.assertEqual(result['sha256'],hashlib.sha256(self.binary).hexdigest())
        self.assertEqual(external_data.extract(FileStorage(self.output),CHILD),external_data.extract(self.binary,CHILD))

    def test_native_depot_version_info_envelope(self):
        self.xml.write_bytes(self.xml_bytes().replace(b'crs:result',b'crs:info'))
        exchange.extract_version(self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),self.binary)

    def test_context_direct_file_envelope_is_distinct_from_full_version(self):
        raw=self.xml_bytes().replace(b'<crs:result>',b'<crs:info/>').replace(b'</crs:result>',b'')
        self.xml.write_bytes(raw)
        with self.assertRaisesRegex(ValueError,'file element'):exchange.extract_version(self.xml,self.output)
        exchange.extract_context(self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),self.binary)
        self.output.unlink()
        self.xml.write_bytes(raw.replace(b'</crs:call_return>',b'<crs:exc>ZXJyb3I=</crs:exc></crs:call_return>'))
        with self.assertRaisesRegex(ValueError,'exception'):exchange.extract_context(self.xml,self.output)
        self.assertFalse(self.output.exists())
        self.xml.write_bytes(raw.replace(b'<crs:info/>',b'<crs:info><crs:ok value="false"/></crs:info>'))
        with self.assertRaisesRegex(ValueError,'rejected context request'):exchange.extract_context(self.xml,self.output)
        self.assertFalse(self.output.exists())

    def test_wrapped_base64_is_decoded_in_bounded_blocks_not_per_line(self):
        binary=s.storage([b'x'*200000],s.text_bytes([s.atom(0)]))
        encoded=base64.b64encode(binary)
        wrapped=b'\r\n'.join(encoded[pos:pos+76] for pos in range(0,len(encoded),76))
        self.xml.write_bytes(self.xml_bytes(binary).replace(encoded,wrapped))
        with mock.patch.object(exchange.base64,'b64decode',wraps=base64.b64decode) as decoder:
            exchange.extract_version(self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),binary)
        self.assertLess(decoder.call_count,20)

    def test_late_exception_duplicate_file_entities_truncation_and_invalid_padding_leave_no_file(self):
        valid=self.xml_bytes()
        cases=[self.xml_bytes(tail='<crs:exc>ZXJyb3I=</crs:exc>'),valid.replace(b'</crs:result>',b'<crs:file>YQ==</crs:file></crs:result>'),
               b'<!DOCTYPE x [<!ENTITY a "x">]>'+valid,valid[:-4],valid.replace(base64.b64encode(self.binary),b'YQ==Yg=='),self.xml_bytes(b'bad storage')]
        for raw in cases:
            self.xml.write_bytes(raw)
            with self.subTest(raw=raw[-30:]),self.assertRaises(ValueError):exchange.extract_version(self.xml,self.output)
            self.assertFalse(self.output.exists())
            self.assertFalse(list(self.work.glob('*.tmp')))

    def test_limits_are_checked_for_xml_decoded_storage_and_individual_records(self):
        self.xml.write_bytes(self.xml_bytes())
        for policy in (dict(message_bytes=10),dict(storage_bytes=10),dict(record_bytes=10)):
            with limits.scope(policy),self.assertRaises(ValueError):exchange.extract_version(self.xml,self.output)
            self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.name=='nt','Windows file sharing')
    def test_release_local_reader_without_rebuilding_or_replacing_destination(self):
        for competing in (False,True):
            source=self.work/('staged-'+str(competing))
            target=self.work/('packet-'+str(competing))
            source.write_bytes(self.binary)
            with self.subTest(competing=competing),source.open('rb') as reader:
                def release(delay):
                    self.assertGreater(delay,0)
                    reader.close()
                    if competing:target.write_bytes(b'other')
                with mock.patch.object(native_storage_file,'sleep',side_effect=release) as wait:
                    if competing:
                        with self.assertRaises(FileExistsError):native_storage_file.publish_new(source,target)
                        self.assertEqual(source.read_bytes(),self.binary)
                        self.assertEqual(target.read_bytes(),b'other')
                    else:
                        native_storage_file.publish_new(source,target)
                        self.assertEqual(target.read_bytes(),self.binary)
                        self.assertFalse(source.exists())
                    wait.assert_called_once()

    @unittest.skipUnless(os.name=='nt','Windows file sharing')
    def test_local_publication_is_bounded_and_other_errors_are_immediate(self):
        for code in (5,32):
            error=PermissionError('blocked')
            error.winerror=code
            with self.subTest(code=code),mock.patch.object(native_storage_file,'sleep') as wait, \
                    mock.patch.object(os,'rename',side_effect=error) as rename:
                with self.assertRaises(PermissionError) as failure:
                    native_storage_file.publish_new(self.xml,self.output)
                self.assertIs(failure.exception,error)
                self.assertEqual(rename.call_count,wait.call_count+1)
                self.assertEqual(wait.call_count,4 if code==32 else 0)
                self.assertLess(sum(c.args[0] for c in wait.call_args_list),1)

    def test_existing_files_are_never_overwritten_or_removed(self):
        self.xml.write_bytes(self.xml_bytes());self.output.write_bytes(b'')
        with self.assertRaises((ValueError,FileExistsError)):exchange.extract_version(self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),b'')
        with self.assertRaises(FileExistsError):exchange.receive('tcp://127.0.0.1:1',self.xml,self.output)
        self.assertEqual(self.output.read_bytes(),b'')

    def test_file_writer_is_byte_identical_to_storage_and_detects_post_validation_change(self):
        payloads,manifest=external_data.records(self.binary)
        records=list(payloads.values());m=s.text_bytes([manifest])
        write(self.output,iter(records),m)
        expected=s.storage(records,m)
        self.assertEqual(self.output.read_bytes(),expected)
        reader=FileStorage(self.output);key=next(iter(reader))
        offset,length=reader.entries[key]
        with self.output.open('r+b') as target:target.seek(offset);target.write(b'X')
        with self.assertRaisesRegex(ValueError,'changed'):reader[key]
        with self.assertRaisesRegex(ValueError,'checksum'):FileStorage(self.output)

    def test_tcp_file_receive_checks_end_marker_and_does_not_retry(self):
        request=self.work/'request.xml';request.write_bytes(b'<request/>')
        for marker in (exchange.END,b'fail'):
            with socket.socket() as listener:
                listener.bind(('127.0.0.1',0));listener.listen(1);port=listener.getsockname()[1]
                def serve():
                    conn,_=listener.accept()
                    with conn:
                        conn.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                        while not raw.endswith(exchange.END):raw+=conn.recv(65536)
                        body=self.xml_bytes();conn.sendall(('HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body))+'\r\n\r\n').encode()+body+marker)
                thread=threading.Thread(target=serve,daemon=True);thread.start()
                args=dict(url='tcp://127.0.0.1:'+str(port),request_file=str(request),output_file=str(self.output),mode='version')
                if marker==exchange.END:
                    result=exchange.run(args);self.assertEqual(self.output.read_bytes(),self.binary);self.output.unlink()
                else:
                    with self.assertRaisesRegex(ValueError,'end marker'):exchange.run(args)
                    self.assertFalse(self.output.exists())
                thread.join(5);self.assertFalse(thread.is_alive())

    def test_tcp_large_content_length_reports_exact_size_before_body(self):
        request=self.work/'request.xml';request.write_bytes(b'<request/>')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(1);port=listener.getsockname()[1]
            def serve():
                conn,_=listener.accept()
                with conn:
                    conn.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                    while not raw.endswith(exchange.END):raw+=conn.recv(65536)
                    conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 4639121818\r\n\r\n')
            thread=threading.Thread(target=serve,daemon=True);thread.start()
            try:
                with limits.scope(dict(message_bytes=2147483648)),self.assertRaisesRegex(ValueError,'4639121818 exceeds message_bytes 2147483648'):
                    exchange.receive('tcp://127.0.0.1:'+str(port),request,self.output)
                self.assertFalse(self.output.exists())
            finally:thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_http_chunked_file_receive_enforces_actual_length_budget(self):
        body=self.xml_bytes();request=self.work/'request.xml';request.write_bytes(b'<request/>')
        requests=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                requests.append(handler.rfile.read(int(handler.headers['Content-Length'])))
                handler.send_response(200);handler.send_header('Transfer-Encoding','chunked');handler.end_headers()
                try:
                    for start in range(0,len(body),13):
                        part=body[start:start+13];handler.wfile.write(('%x\r\n'%len(part)).encode()+part+b'\r\n')
                    handler.wfile.write(b'0\r\n\r\n')
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
            def log_message(*args):pass
        with http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                args=dict(url='http://127.0.0.1:'+str(server.server_port),request_file=str(request),output_file=str(self.output),mode='version')
                with limits.scope({}),mock.patch.dict(limits.DEFAULTS,message_bytes=32,storage_bytes=32), \
                        mock.patch.object(exchange,'receive',side_effect=AssertionError('The XML must not be spooled')):
                    result=exchange.run(args)
                    self.assertEqual(result['sha256'],hashlib.sha256(self.binary).hexdigest())
                    self.assertEqual(self.output.read_bytes(),self.binary)
                self.output.unlink()
                with limits.scope(dict(message_bytes=32)),self.assertRaisesRegex(ValueError,'byte limit'):exchange.run(args)
                self.assertFalse(self.output.exists())
                self.assertEqual(requests,[b'<request/>',b'<request/>'])
            finally:server.shutdown();thread.join(5)

    def test_disk_space_is_rechecked_during_decoding_and_partial_output_is_removed(self):
        payloads,manifest=external_data.records(self.binary)
        extra=b'x'*200000
        version=s.storage([*payloads.values(),extra],s.text_bytes([manifest]))
        self.xml.write_bytes(self.xml_bytes(version))
        space=mock.Mock(side_effect=[mock.Mock(free=100000),mock.Mock(free=0)])
        with mock.patch.object(limits.shutil,'disk_usage',space), \
                mock.patch.object(limits,'DISK_CHECK_INTERVAL',64000), \
                self.assertRaisesRegex(ValueError,'Insufficient disk space for decoded storage'):
            exchange.extract_version(self.xml,self.output)
        self.assertEqual(space.call_args_list,[mock.call(self.work),mock.call(self.work)])
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.work.glob('*.tmp')),[])
        with limits.scope({}),mock.patch.dict(limits.DEFAULTS,storage_bytes=32,record_bytes=4096):
            exchange.extract_version(self.xml,self.output)
            reader=FileStorage(self.output)
            key=hashlib.sha1(extra).hexdigest()
            self.assertIn(key,reader)
            with self.assertRaisesRegex(ValueError,'exceeds record_bytes'):reader[key]

    def test_policy_defaults_validation_and_scopes_do_not_leak(self):
        with mock.patch.dict(os.environ,{},clear=True):
            self.assertEqual(limits.get('message_bytes'),8*limits.GiB)
            for value in (True,0,-1,1.5,'32'):
                with self.assertRaises(ValueError):limits.validate(dict(message_bytes=value))
            with self.assertRaises(ValueError):limits.validate(dict(unlimited=True))
            with self.assertRaises(ValueError):limits.parse('{"message_bytes":1,"message_bytes":2}')
            with limits.scope(dict(message_bytes=17)):self.assertEqual(limits.get('message_bytes'),17)
            self.assertEqual(limits.get('message_bytes'),8*limits.GiB)
            path=self.work/'limits.json';path.write_text('{"message_bytes":19}',encoding='utf-8')
            with mock.patch.dict(os.environ,CRS_LIMITS_FILE=str(path)):self.assertEqual(limits.get('message_bytes'),19)

    def test_configurable_native_cf_and_export_budgets_are_distinct(self):
        from crs_tools.formats import cf_records
        from crs_tools.exports import configuration_export
        with limits.scope(dict(storage_bytes=16)),self.assertRaises(ValueError):s.decode_storage(base64.b64encode(self.binary).decode())
        with limits.scope(dict(record_bytes=3)),self.assertRaises(ValueError):s.inflate(s.compress(b'four'))
        cf=self.work/'base.cf'
        cf_records.write_cf(cf,dict(root=b'r',version=b'v',versions=b'vs'))
        with limits.scope(dict(cf_bytes=1)),self.assertRaises(ValueError):cf_records.read_cf(cf)
        with limits.scope(dict(image_bytes=1)),self.assertRaises(ValueError):cf_records.read_cf(cf)
        export=self.work/'export';export.mkdir();(export/'asset.bin').write_bytes(b'oversized')
        with limits.scope(dict(export_file_bytes=1)),mock.patch.object(Path,'read_bytes',side_effect=AssertionError('must reject before reading')),self.assertRaises(ValueError):
            configuration_export.inventory(export)
        (export/'other.bin').write_bytes(b'other')
        with limits.scope(dict(export_files=1)),self.assertRaisesRegex(ValueError,'export_files'):
            configuration_export.inventory(export)

    @unittest.skipUnless(shutil.which('oscript') or Path('C:/Program Files/OneScript/bin/oscript.exe').is_file(),'OneScript unavailable')
    def test_onescript_uses_same_policy_and_does_not_cache_failed_validation(self):
        root=Path(__file__).resolve().parents[1]
        entry=self.work/'limits.os'
        entry.write_text('#Использовать "'+root.as_posix()+'"\n'+'''
Если АргументыКоманднойСтроки[0] = "valid" Тогда
 Если CRSToolsТранспортХранилища.МаксимальныйРазмерСообщения() <> 17 Тогда ВызватьИсключение "Wrong policy value"; КонецЕсли;
 Если CRSToolsОграниченияДанных.Значение("export_files", 65536) <> 2 Тогда ВызватьИсключение "Wrong file count policy"; КонецЕсли;
 Для Индекс = 1 По 2 Цикл
  Отказ = Ложь; Попытка CRSToolsТранспортХранилища.ПроверитьРазмерСообщения(18); Исключение Отказ = Истина; КонецПопытки;
  Если Не Отказ Тогда ВызватьИсключение "Transport ignored policy"; КонецЕсли;
 КонецЦикла;
Иначе
 Для Индекс = 1 По 2 Цикл
  Отказ = Ложь; Попытка CRSToolsТранспортХранилища.МаксимальныйРазмерСообщения(); Исключение Отказ = Истина; КонецПопытки;
  Если Не Отказ Тогда ВызватьИсключение "Invalid policy fell back to defaults"; КонецЕсли;
 КонецЦикла;
КонецЕсли;
''',encoding='utf-8-sig')
        (self.work/'oscript.cfg').write_text('lib.additional='+str(root/'oscript_modules'),encoding='utf-8-sig')
        exe=shutil.which('oscript') or 'C:/Program Files/OneScript/bin/oscript.exe'
        for policy,mode in [(dict(message_bytes=17,export_files=2),'valid'),(dict(message_bytes=0),'invalid'),(dict(unknown=17),'invalid')]:
            done=subprocess.run([exe,str(entry),mode],env=dict(os.environ,CRS_LIMITS_JSON=json.dumps(policy)),capture_output=True,timeout=30)
            self.assertEqual(done.returncode,0,(done.stdout+done.stderr).decode('utf-8',errors='replace'))

    def test_python_sources_transfer_graph_once_and_reject_a_changed_version(self):
        from xml.etree import ElementTree as E
        from test_repository_cache import REPO,NEW,context

        root=Path(__file__).resolve().parents[1]
        sys.path.insert(0,str(root/'src'))
        from crs_tools.agent import cli as agent_cli

        raw=base64.b64decode(context({ROOT:docs(ROOT,s.ZERO)}))
        q='{'+exchange.NS+'}';requests=[];state=dict(version=OLD,change=False)
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                query=E.fromstring(handler.rfile.read(int(handler.headers['Content-Length'])))
                method=query.get('name');requests.append(method);response=E.Element(q+'call_return')
                if method=='DevDepot_depotInfo':
                    E.SubElement(E.SubElement(E.SubElement(response,q+'info'),q+'info'),q+'depotID',value=REPO)
                elif method=='DevDepot_latestVerID':
                    E.SubElement(response,q+'verID',value=state['version'])
                elif method=='DevDepot_updateInfo':
                    E.SubElement(response,q+'info')
                    E.SubElement(response,q+'file').text=base64.b64encode(raw).decode()
                    if state['change']:state['version']=NEW
                else:
                    handler.send_error(400);return
                body=E.tostring(response,encoding='utf-8')
                handler.send_response(200);handler.send_header('Content-Length',str(len(body)))
                handler.end_headers();handler.wfile.write(body)
            def log_message(*args):pass
        with http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                config=dict(url='http://127.0.0.1:'+str(server.server_port),platform='8.5.1.1529',
                    username='reader',password_env='CRS_TEST_FILE_CONTEXT_PASSWORD')
                req=dict(schema=1,action='partial.sources',profile='lab',params=dict(snapshot_ids=[],streams=[]))
                with mock.patch.dict(os.environ,CRS_TEST_FILE_CONTEXT_PASSWORD=''):
                    result=agent_cli.backend(req,config)
                    self.assertEqual((result['context'],result['repository_version']),(raw,OLD))
                    self.assertEqual(requests.count('DevDepot_updateInfo'),1)
                    snapshots=agent_cli.backend(dict(req,params=dict(req['params'],include_context=False)),config)
                    self.assertEqual(snapshots['snapshots'],{})
                    self.assertNotIn('context',snapshots)
                    self.assertEqual(requests.count('DevDepot_updateInfo'),1)
                    state['change']=True
                    with self.assertRaises(agent_cli.CLIError):agent_cli.backend(req,config)
                    self.assertEqual(requests.count('DevDepot_updateInfo'),2)
            finally:server.shutdown();thread.join(5)

    @unittest.skipUnless(shutil.which('oscript') or Path('C:/Program Files/OneScript/bin/oscript.exe').is_file(),'OneScript unavailable')
    def test_onescript_http_checks_received_bytes_and_retains_readable_response(self):
        root=Path(__file__).resolve().parents[1];body='<answer>Ответ сервера</answer>'.encode('utf-8')
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                handler.rfile.read(int(handler.headers['Content-Length']));handler.send_response(201)
                handler.send_header('Content-Length',str(len(body)));handler.send_header('Content-Type','application/xml; charset=utf-8');handler.end_headers();handler.wfile.write(body)
            def log_message(*args):pass
        request=self.work/'request.xml';request.write_bytes(b'<r/>')
        entry=self.work/'check.os';entry.write_text((root/'tests/check-transport.os').read_text(encoding='utf-8-sig').replace('#Использовать ".."','#Использовать "'+root.as_posix()+'"',1),encoding='utf-8-sig')
        (self.work/'oscript.cfg').write_text('lib.additional='+str(root/'oscript_modules'),encoding='utf-8-sig')
        exe=shutil.which('oscript') or 'C:/Program Files/OneScript/bin/oscript.exe'
        with http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for policy,mode in [(dict(),'ok'),(dict(message_bytes=17),'message_bytes')]:
                    env=dict(os.environ,CRS_LIMITS_JSON=json.dumps(policy));env.pop('CRS_IO_PYTHON',None)
                    done=subprocess.run([exe,str(entry),'http://127.0.0.1:'+str(server.server_port),str(request),str(self.work/'text.xml'),mode],env=env,capture_output=True,timeout=30)
                    self.assertEqual(done.returncode,0,(done.stdout+done.stderr).decode('utf-8',errors='replace'))
                self.assertEqual((self.work/'text.xml').read_text(encoding='utf-8-sig'),body.decode('utf-8'))
            finally:server.shutdown();thread.join(5)


if __name__=='__main__':unittest.main()
