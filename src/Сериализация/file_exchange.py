"""Bounded HTTP/TCP receive and streaming CRS base64 extraction to new files."""
import base64
from contextlib import contextmanager
import errno
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import tempfile
import time
from urllib.parse import urlsplit,quote
import uuid
from xml.parsers import expat

import resource_limits as limits
from native_storage_file import FileStorage,publish_new

CHUNK = 64*1024
DISK_CHECK_INTERVAL = 16*1024*1024
NS = 'http://v8.1c.ru/8.2/crs'
END = bytes.fromhex('6653b2a6')


def request_method(path):
    """Read only the opening call tag; never retain authentication or payload."""
    method=None
    class Found(Exception):pass
    parser=expat.ParserCreate(namespace_separator='|')
    def start(name,attrs):
        nonlocal method
        candidate=attrs.get('name','')
        if name==NS+'|call' and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,95}',candidate):method=candidate
        raise Found()
    def forbidden(*args):raise Found()
    parser.StartElementHandler=start
    parser.StartDoctypeDeclHandler=forbidden
    try:
        with Path(path).open('rb') as stream:parser.Parse(stream.read(4096),False)
    except (Found,expat.ExpatError,OSError):pass
    return method


def trace_rpc(row):
    """Opt-in bounded metadata log. Diagnostic failure cannot change a write."""
    target=os.environ.get('CRS_RPC_TRACE')
    if not target:return
    try:
        path=Path(target)
        if path.exists() and (path.is_symlink() or path.stat().st_size>16*1024*1024):return
        with path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row,separators=(',',':'))+'\n')
    except (OSError,ValueError):pass


def receive(url, request_file, output):
    output = Path(output)
    owned = False
    try:
        with output.open('xb') as destination:
            owned = True
            result = _receive(url, request_file, destination.write, limits.get('message_bytes'))
    except BaseException:
        if owned:output.unlink(missing_ok=True)
        raise
    return dict(result, file=str(output.resolve()))


def _receive(url, request_file, write, response_budget, *, require_success=False):
    request_file = Path(request_file)
    size = request_file.stat().st_size
    if not 0 < size <= limits.get('message_bytes'): raise ValueError('Request exceeds message byte limit')
    parts = urlsplit(url)
    if parts.scheme not in ('tcp','http','https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('Invalid repository transport URL')
    count = 0; digest = hashlib.sha256()
    method=request_method(request_file);started=time.monotonic();code=None;length=None;completed=False
    def check_header():
        if require_success and code!=200:raise ValueError('Repository returned HTTP status '+str(code))
        if response_budget is not None and length is not None and length>response_budget:
            raise ValueError(f'Response Content-Length {length} exceeds message_bytes {response_budget}')

    def copy(source, remaining=None):
        nonlocal count
        while remaining is None or remaining:
            chunk = source.read(CHUNK if remaining is None else min(CHUNK,remaining))
            if not chunk:
                if remaining: raise ValueError('Truncated repository response')
                break
            count += len(chunk)
            if response_budget is not None and count>response_budget:raise ValueError('Response exceeds message byte limit')
            write(chunk)
            digest.update(chunk)
            if remaining is not None: remaining -= len(chunk)
    try:
        with request_file.open('rb') as request:
            if parts.scheme == 'tcp':
                with socket.create_connection((parts.hostname,parts.port or 1542),timeout=60) as sock:
                    with sock.makefile('rb') as source:
                        if source.read(5) != bytes.fromhex('53f5c61a7b'): raise ValueError('Invalid repository TCP greeting')
                        sock.sendall(('POST / HTTP/1.1\r\nContent-Type: application/xml\r\nContent-Length: '+str(size)+'\r\n\r\n').encode())
                        for chunk in iter(lambda: request.read(CHUNK), b''): sock.sendall(chunk)
                        sock.sendall(END)
                        header = bytearray()
                        while not header.endswith(b'\r\n\r\n'):
                            chunk = source.read(1)
                            if not chunk: raise ValueError('Truncated TCP response header')
                            header += chunk
                            if len(header) > 65536: raise ValueError('Oversized TCP response header')
                        rows = header.decode('ascii').replace('\r','').split('\n')
                        if not re.fullmatch(r'HTTP/1\.[01] [0-9]{3}(?: .*)?',rows[0]): raise ValueError('Invalid TCP status line')
                        code = int(rows[0].split()[1]); length = None
                        for row in rows[1:]:
                            if not row: continue
                            key,separator,value = row.partition(':')
                            if not separator: raise ValueError('Invalid TCP header field')
                            key,value = key.strip().lower(),value.strip()
                            if key == 'content-length':
                                if length is not None or not re.fullmatch(r'[0-9]{1,19}',value): raise ValueError('Invalid Content-Length')
                                length = int(value)
                            if key == 'transfer-encoding' or key == 'content-encoding' and value.lower() != 'identity':
                                raise ValueError('Unsupported TCP response encoding')
                        if length is None: raise ValueError('Missing response Content-Length')
                        check_header()
                        copy(source,length)
                        if source.read(4) != END: raise ValueError('Invalid TCP end marker')
            else:
                connection = (http.client.HTTPSConnection if parts.scheme=='https' else http.client.HTTPConnection)(parts.hostname,parts.port,timeout=60)
                try:
                    path=quote(parts.path or '/',safe="/%:@!$&'()*+,;=-._~")
                    connection.request('POST',path,request,headers={'Content-Length':str(size),'Content-Type':'application/xml'})
                    response = connection.getresponse(); code = response.status
                    lengths = [value for key,value in response.getheaders() if key.lower()=='content-length']
                    if len(lengths)>1 or lengths and not re.fullmatch(r'[0-9]{1,19}',lengths[0]):raise ValueError('Invalid HTTP Content-Length')
                    if lengths:
                        length=int(lengths[0])
                    if response.getheader('Content-Encoding','identity').lower() != 'identity': raise ValueError('Unsupported HTTP response encoding')
                    if lengths and response.getheader('Transfer-Encoding'): raise ValueError('Ambiguous HTTP framing')
                    check_header()
                    copy(response)
                    if lengths and count != int(lengths[0]): raise ValueError('Truncated HTTP response')
                finally: connection.close()
        completed=True
    except BaseException as error:
        if method and isinstance(error,ValueError):raise ValueError('RPC '+method+': '+str(error)) from None
        raise
    finally:
        trace_rpc(dict(rpc=method or 'unknown',request_bytes=size,response_code=code,
                       content_length=length,received_bytes=count,outcome='received' if completed else 'failed',
                       elapsed_ms=round((time.monotonic()-started)*1000)))
    return dict(code=code,bytes=count,sha256=digest.hexdigest())


def extract_version(xml_file, output):
    return _extract_storage(xml_file,output,False)


def extract_context(xml_file, output):
    """updateInfo has an info sibling and a direct call_return/file child."""
    return _extract_storage(xml_file,output,True)


def receive_version(url, request_file, output):
    with storage_decoder(output,context=False) as (feed,result):
        response=_receive(url,request_file,feed,limits.overrides().get('message_bytes'),require_success=True)
    return dict(result,code=response['code'])


def select_objects(xml_file,output,object_ids):
    """Validate a whole versionObjects reply while retaining selected rows.

    A historical version can describe tens of thousands of unrelated objects.
    OneScript must not construct those objects just to find a few UUIDs.
    """
    import xml.etree.ElementTree as ET
    xml_file,output=Path(xml_file),Path(output)
    if xml_file.stat().st_size>limits.get('message_bytes'):raise ValueError('XML response exceeds message byte limit')
    wanted={str(uuid.UUID(value)) for value in object_ids}
    if not wanted or len(wanted)!=len(object_ids) or len(wanted)>1000:raise ValueError('Invalid descriptor selector')
    if output.exists():raise ValueError('Descriptor output already exists')
    stack=[];nodes=[];row=None;row_bytes=0;rows=[];seen=set();maps=0;paths=[];matches=[]
    parser=expat.ParserCreate(namespace_separator='|');parser.buffer_text=True
    def start(name,attrs):
        nonlocal row,row_bytes,maps,nodes
        if not name.startswith(NS+'|'):raise ValueError('Invalid descriptor namespace')
        local=name.split('|',1)[1];stack.append(local)
        if len(stack)<=4 and stack not in paths and len(paths)<16:paths.append(list(stack))
        if attrs.get('value','').lower() in wanted and len(matches)<8:matches.append(list(stack))
        if len(stack)>64:raise ValueError('Excessive descriptor XML nesting')
        if len(stack)==1 and local!='call_return':raise ValueError('Expected descriptor call_return')
        if stack==['call_return','ok'] and attrs.get('value') not in ('true','1'):raise ValueError('Repository rejected descriptor request')
        if any(tag in ('exc','exception') for tag in stack) and attrs.get('value','').strip():raise ValueError('Repository returned an exception')
        if stack==['call_return','objects']:maps+=1
        if stack==['call_return','objects','value']:row=ET.Element('{'+NS+'}value',attrs);nodes=[row];row_bytes=0
        elif row is not None:
            node=ET.SubElement(nodes[-1],'{'+NS+'}'+local,attrs);nodes.append(node)
        if row is not None:
            row_bytes+=len(name.encode('utf-8'))+sum(len(key.encode('utf-8'))+len(value.encode('utf-8')) for key,value in attrs.items())
            if row_bytes>limits.get('record_bytes'):raise ValueError('Oversized descriptor row')
    def chars(value):
        nonlocal row_bytes
        if any(name in ('exc','exception') for name in stack) and value.strip():raise ValueError('Repository returned an exception')
        if row is not None:
            row_bytes+=len(value.encode('utf-8'))
            if row_bytes>limits.get('record_bytes'):raise ValueError('Oversized descriptor row')
            if value.strip():nodes[-1].text=(nodes[-1].text or '')+value
    def end(name):
        nonlocal row
        if row is not None:
            if stack==['call_return','objects','value']:
                identifiers=row.findall('.//{'+NS+'}info//{'+NS+'}id')
                key=identifiers[0].get('value','').lower() if len(identifiers)==1 else None
                if len(identifiers)>1 and any(node.get('value','').lower() in wanted for node in identifiers):
                    raise ValueError('Ambiguous selected object descriptor identity')
                if key in wanted:
                    if key in seen:raise ValueError('Duplicate selected object descriptor')
                    seen.add(key);rows.append(row)
                row=None;nodes.clear()
            else:nodes.pop()
        stack.pop()
    def forbidden(*args):raise ValueError('DTD and entity declarations are forbidden')
    parser.StartElementHandler=start;parser.CharacterDataHandler=chars;parser.EndElementHandler=end
    parser.StartDoctypeDeclHandler=forbidden;parser.EntityDeclHandler=forbidden;parser.ExternalEntityRefHandler=forbidden
    consumed=0
    try:
        with xml_file.open('rb') as source:
            for chunk in iter(lambda:source.read(CHUNK),b''):
                consumed+=len(chunk)
                if consumed>limits.get('message_bytes'):raise ValueError('XML response exceeds message byte limit')
                parser.Parse(chunk,False)
        parser.Parse(b'',True)
    except expat.ExpatError:raise ValueError('Malformed descriptor response XML') from None
    if maps!=1:raise ValueError('Missing or duplicate descriptor objects map')
    root=ET.Element('{'+NS+'}call_return');group=ET.SubElement(root,'{'+NS+'}objects');group.extend(rows)
    raw=ET.tostring(root,encoding='utf-8')
    trace_rpc(dict(rpc='versionObjectsSelect',source_bytes=consumed,selected_rows=len(rows),wanted_count=len(wanted),schema_paths=paths,matched_paths=matches))
    if len(raw)>limits.get('message_bytes'):raise ValueError('Selected descriptor XML exceeds message byte limit')
    with output.open('xb') as destination:destination.write(raw)
    return dict(file=str(output.resolve()),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),objects=len(rows))


def _extract_storage(xml_file, output, context):
    xml_file=Path(xml_file)
    xml_budget=limits.get('message_bytes') if context else limits.overrides().get('message_bytes')
    if xml_budget is not None and xml_file.stat().st_size>xml_budget:
        raise ValueError('XML response exceeds message byte limit')
    with storage_decoder(output,context=context) as (feed,result), xml_file.open('rb') as source:
        consumed=0
        for chunk in iter(lambda:source.read(CHUNK),b''):
            consumed+=len(chunk)
            if xml_budget is not None and consumed>xml_budget:
                raise ValueError('XML response exceeds message byte limit')
            feed(chunk)
    return result


class OutputSpace:
    """Recheck free space by write volume and account for bytes between checks."""
    def __init__(self, directory):
        self.directory=directory
        self.remaining=0

    def consume(self,size):
        if size>self.remaining:
            free=shutil.disk_usage(self.directory).free
            if size>free:
                raise ValueError(f'Insufficient disk space for decoded storage: need {size} bytes, available {free}')
            self.remaining=min(free,DISK_CHECK_INTERVAL)
        self.remaining-=size


@contextmanager
def storage_decoder(output, *, context):
    output=Path(output)
    storage_budget=limits.get('storage_bytes') if context else limits.overrides().get('storage_bytes')
    if output.exists(): raise ValueError('Version output already exists')
    temporary = output.with_name(output.name+'.'+uuid.uuid4().hex+'.tmp')
    stack=[]; pending=''; padded=False; found=0; results=0; count=0; digest=hashlib.sha256()
    space=None if context else OutputSpace(temporary.parent)
    result={}
    owned=False
    parser=expat.ParserCreate(namespace_separator='|')
    # Designer wraps base64 into short lines. Aggregate character callbacks so
    # CR/LF do not cause millions of tiny Python decoder calls on large replies.
    parser.buffer_text=True;parser.buffer_size=CHUNK
    try:
        with temporary.open('xb',buffering=0) as destination:
            owned=True
            def start(name, attrs):
                nonlocal found,results
                if not name.startswith(NS+'|'): raise ValueError('Invalid repository XML namespace')
                local=name.split('|',1)[1]; stack.append(local)
                if len(stack)>64:raise ValueError('Excessive repository XML nesting')
                if len(stack)==1 and local!='call_return': raise ValueError('Repository did not return call_return')
                if len(stack)==2 and local in ('info','result'): results+=1
                if context and local=='ok' and 'value' in attrs and attrs['value'] not in ('true','1'):
                    raise ValueError('Repository rejected context request')
                if local in ('exc','exception') and attrs.get('value','').strip():
                    raise ValueError('Repository returned an exception')
                if local=='file':
                    valid=len(stack)==2 if context else len(stack)==3 and stack[1] in ('info','result')
                    if not valid or found: raise ValueError('Invalid or duplicate version file element')
                    found+=1
                elif 'file' in stack: raise ValueError('Nested element in base64 data')
            def characters(value):
                nonlocal pending,padded,count
                if stack[-1:] == ['file'] and (len(stack)==2 if context else len(stack)==3 and stack[1] in ('info','result')):
                    value=value.translate({ord(c):None for c in ' \t\r\n'})
                    if padded and value: raise ValueError('Data after base64 padding')
                    pending+=value; length=len(pending)//4*4
                    block,pending=pending[:length],pending[length:]
                    if not block:return
                    if '=' in block:
                        if not re.fullmatch(r'[A-Za-z0-9+/]*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)',block): raise ValueError('Invalid base64 padding')
                        padded=True
                        if pending: raise ValueError('Data after base64 padding')
                    raw=base64.b64decode(block,validate=True); count+=len(raw)
                    if storage_budget is not None and count>storage_budget:raise ValueError('Decoded storage exceeds byte limit')
                    if space is not None:space.consume(len(raw))
                    if destination.write(raw)!=len(raw):raise ValueError('Incomplete write of decoded storage')
                    digest.update(raw)
                elif any(name in ('exc','exception') for name in stack) and value.strip():
                    raise ValueError('Repository returned an exception')
            def end(name):
                if stack[-1]=='file' and pending: raise ValueError('Incomplete base64 data')
                stack.pop()
            def forbidden(*args): raise ValueError('DTD and entity declarations are forbidden')
            parser.StartElementHandler=start;parser.EndElementHandler=end;parser.CharacterDataHandler=characters
            parser.StartDoctypeDeclHandler=forbidden;parser.EntityDeclHandler=forbidden;parser.ExternalEntityRefHandler=forbidden
            def feed(chunk):
                try:parser.Parse(chunk,False)
                except expat.ExpatError:raise ValueError('Malformed repository response XML') from None

            yield feed,result
            parser.Parse(b'',True)
            if found!=1 or results!=1:raise ValueError('Missing or duplicate version result')
        FileStorage(temporary)  # Index, every record and whole-file checksum before publication.
        publish_new(temporary,output)
        result.update(file=str(output.resolve()),bytes=count,sha256=digest.hexdigest())
    except expat.ExpatError:
        raise ValueError('Malformed repository response XML') from None
    except OSError as error:
        if error.errno in (errno.ENOSPC,getattr(errno,'EDQUOT',errno.ENOSPC)) or getattr(error,'winerror',None)==112:
            raise ValueError('Insufficient disk space for decoded storage') from None
        raise
    finally:
        if owned:temporary.unlink(missing_ok=True)


def inspect_xml(path, target=None, *, statistics=False, object_ids=None):
    """Validate the whole reply, optionally selecting statistics without a DOM."""
    from decimal import Decimal, InvalidOperation
    path=Path(path);budget=limits.get('message_bytes')
    if path.stat().st_size>budget:raise ValueError('XML response exceeds message byte limit')
    if target is not None:target=str(__import__('uuid').UUID(str(target))).lower()
    wanted=None
    if statistics and object_ids is not None:
        if not isinstance(object_ids,list):raise ValueError('Statistics object_ids must be a list')
        ids=[str(uuid.UUID(value)) for value in object_ids]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate statistics selector')
        wanted=set(ids)
    parser=expat.ParserCreate(namespace_separator='|');parser.buffer_text=True
    stack=[];errors=[];matches=0;found=None;row={};root=None;rows={};seen=set();maps=0
    selecting=statistics or target is not None
    def selected(oid):return (wanted is None or oid in wanted) if statistics else oid==target
    def start(name,attrs):
        nonlocal row,root,matches,maps
        namespace,separator,name=name.rpartition('|')
        if not separator or namespace!=NS:raise ValueError('Invalid repository XML namespace')
        stack.append(name)
        if len(stack)>64:raise ValueError('Excessive repository XML nesting')
        if len(stack)==1:
            root=name
            if root not in ('call_return','call_exception'):raise ValueError('Expected repository call_return')
        if stack==['call_return','statMap']:
            maps+=1
            if statistics and maps>1:raise ValueError('Duplicate statistics map')
        if not selecting:return
        if stack==['call_return','statMap','value']:row={}
        if stack[:3]!=['call_return','statMap','value']:return
        if len(stack)==4 and name=='first':
            if statistics and 'id' in row:raise ValueError('Duplicate statistics object ID')
            row['id']=attrs.get('value','').lower()
            if selected(row['id']):
                if statistics:
                    if row['id'] in seen:raise ValueError('Duplicate object statistics')
                    seen.add(row['id'])
                    if str(uuid.UUID(row['id']))!=row['id']:raise ValueError('Invalid statistics UUID')
                matches+=1
                if not statistics and matches>1:raise ValueError('Duplicate object statistics')
        if len(stack)==5 and stack[3]=='second':
            value=attrs.get('value','')
            if name=='verNum':
                try:row['version']=Decimal(value)
                except InvalidOperation:raise ValueError('Invalid object version') from None
                if not row['version'].is_finite():raise ValueError('Invalid object version')
            elif name=='revised':row['captured']=value.lower()=='true'
            elif name=='revisorID':row['user']=value
            elif name=='reviseDate':row['capture_date']=value
    def text(value):
        if root=='call_exception' or any(n in ('exc','exception') for n in stack):errors.append(value)
    def end(name):
        nonlocal found
        if selecting and stack==['call_return','statMap','value']:
            if statistics and not row.get('id'):raise ValueError('Missing statistics object ID')
            if selected(row.get('id')):
                if statistics:rows[row['id']]=dict(row)
                else:found=dict(row)
        stack.pop()
    def forbidden(*args):raise ValueError('DTD and entity declarations are forbidden')
    parser.StartElementHandler=start;parser.EndElementHandler=end;parser.CharacterDataHandler=text
    parser.StartDoctypeDeclHandler=forbidden;parser.EntityDeclHandler=forbidden;parser.ExternalEntityRefHandler=forbidden
    try:
        with path.open('rb') as source:
            consumed=0
            for chunk in iter(lambda:source.read(CHUNK),b''):
                consumed+=len(chunk)
                if consumed>budget:raise ValueError('XML response exceeds message byte limit')
                parser.Parse(chunk,False)
        parser.Parse(b'',True)
    except expat.ExpatError:raise ValueError('Malformed repository response XML') from None
    error=''.join(errors).strip()
    if root=='call_exception' or error:
        try:message=base64.b64decode(''.join(error.split()),validate=True).decode('utf-8')
        except (ValueError,UnicodeError):raise ValueError('Invalid repository exception') from None
        raise ValueError(message or 'Repository returned an exception')
    def finish(value,complete=False):
        number=value.get('version')
        if number is not None and (not number.is_finite() or abs(number)>2**63-1):raise ValueError('Invalid object version')
        if complete and (number is None or number!=number.to_integral_value()):raise ValueError('Missing/noninteger statistics version')
        value['version']=None if number is None else int(number) if number==number.to_integral_value() else float(number)
        value.setdefault('captured',False);value.setdefault('user','');value.setdefault('capture_date','')
        return value
    if statistics:
        if maps!=1:raise ValueError('Missing statistics map')
        result=[]
        for value in rows.values():
            value=finish(value,True);value['date_token']='@'+value.pop('capture_date');result.append(value)
        return dict(states=result)
    if found is not None:finish(found)
    return dict(found=found is not None,state=found)


def run(request):
    if request['mode']=='xml-objects':return select_objects(request['xml_file'],request['output_file'],request['object_ids'])
    if request['mode']=='xml-statistics-many':return inspect_xml(request['xml_file'],statistics=True,object_ids=request.get('object_ids'))
    if request['mode'] in ('xml-check','xml-statistics'):
        return inspect_xml(request['xml_file'],request.get('object_id') if request['mode']=='xml-statistics' else None)
    output=Path(request['output_file'])
    if output.exists():raise ValueError('Response output already exists')
    if request['mode']=='version':
        try:return receive_version(request['url'],request['request_file'],output)
        except http.client.HTTPException:raise ValueError('Invalid HTTP response framing') from None
    with tempfile.TemporaryDirectory(prefix='crs-receive-') as folder:
        raw=Path(folder)/'response.xml'
        try:response=receive(request['url'],request['request_file'],raw)
        except http.client.HTTPException:raise ValueError('Invalid HTTP response framing') from None
        if request['mode']=='context':
            if response['code']!=200:raise ValueError('Repository returned HTTP status '+str(response['code']))
            result=extract_context(raw,output);result['code']=response['code'];return result
        if request['mode']!='exchange':raise ValueError('Unknown file exchange mode')
        # Publish without replacement, even across temporary/output filesystems.
        owned=False
        try:
            target=output.open('xb');owned=True
            with raw.open('rb') as source, target:
                for chunk in iter(lambda:source.read(CHUNK),b''):target.write(chunk)
        except BaseException:
            if owned:output.unlink(missing_ok=True)
            raise
        return dict(response,file=str(output.resolve()))


if __name__=='__main__':
    from serializer_cli import run as cli
    cli(run)
