"""Bounded HTTP/TCP exchange and streaming CRS base64 file processing."""
import base64
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
import errno
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time
from urllib.parse import urlsplit,quote
import uuid
from xml.parsers import expat

from crs_tools.runtime import resource_limits as limits
from crs_tools.runtime.resource_limits import OutputSpace
from crs_tools.formats.native_storage_file import FileStorage,publish_new

CHUNK = 64*1024
_TRACE_RUN = uuid.uuid4().hex
received_counter = ContextVar('crs_received_counter', default=None)
NS = 'http://v8.1c.ru/8.2/crs'
END = bytes.fromhex('6653b2a6')


class RepositoryHTTPError(ValueError):
    def __init__(self, status, method):
        self.status = status
        prefix = f'RPC {method}: ' if method else ''
        super().__init__(f'{prefix}Repository returned HTTP status {status}')


class TransferLimitError(ValueError):
    """A transfer exceeded its configured request, response or storage budget."""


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
        with path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(row,run_id=_TRACE_RUN),separators=(',',':'))+'\n')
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
    @contextmanager
    def chunks():
        with request_file.open('rb') as request:
            yield iter(lambda: request.read(CHUNK), b'')
    return _receive_request(url, chunks, size, request_method(request_file), write,
                            response_budget, require_success=require_success)


def receive_rpc(url, method, body, write, *, timeout, automatic_size=False):
    """Send an in-memory RPC and stream its successful response to a consumer."""
    budget = limits.overrides().get('message_bytes') if automatic_size else limits.get('message_bytes')
    return _receive_request(url, lambda: nullcontext((body,)), len(body), method, write,
                            budget, require_success=True, timeout=timeout)


def _check_request_size(size, *, disk_backed):
    budget = limits.overrides().get('message_bytes') if disk_backed else limits.get('message_bytes')
    if size <= 0 or budget is not None and size > budget:
        raise TransferLimitError('Request exceeds message byte limit')


@contextmanager
def stage_packet(path, checksum, directory, prefix, suffix, check_deadline):
    """Freeze the bytes approved for release, then encode this copy in three-byte blocks."""
    block_size = CHUNK - CHUNK % 3
    with tempfile.TemporaryFile(dir=directory) as frozen:
        with Path(path).open('rb') as source:
            size = os.fstat(source.fileno()).st_size
            budget = limits.get('packet_bytes', file_backed=True)
            if size <= 0 or budget is not None and size > budget:
                raise ValueError('Invalid commit packet size')
            request_size = len(prefix) + 4 * ((size + 2) // 3) + len(suffix)
            _check_request_size(request_size, disk_backed=True)
            space = OutputSpace(directory, purpose='commit packet')
            space.require(size)
            digest = hashlib.sha256()
            remaining = size
            while remaining:
                check_deadline()
                length = min(CHUNK, remaining)
                chunk = source.read(length)
                if len(chunk) != length:
                    raise ValueError('Commit packet size changed during staging')
                space.consume(length)
                frozen.write(chunk)
                digest.update(chunk)
                remaining -= length
            if source.read(1) or digest.hexdigest() != checksum:
                raise ValueError('Approved commit packet changed before capture')
        frozen.seek(0)

        def encoded():
            yield prefix
            for block in iter(lambda: frozen.read(block_size), b''):
                check_deadline()
                yield base64.b64encode(block)
            yield suffix

        yield request_size, encoded()


def receive_staged_rpc(url, method, request, write, *, timeout):
    size, chunks = request
    return _receive_request(url, lambda: nullcontext(chunks), size, method, write, limits.get('message_bytes'),
                            require_success=True, timeout=timeout, disk_backed=True)


def tcp_parameters(url):
    match = re.fullmatch(r'tcp://(\[[0-9a-f:.]+\]|[^:/\s?#@]+)(?::([0-9]{1,5}))?(?:/([^\s?#]*))?',
                         url, re.IGNORECASE)
    if match is None:
        raise ValueError('Invalid TCP repository address')
    host, port, repository = match.groups()
    port = int(port) if port is not None else 1542
    repository = repository or ''
    if not 1 <= port <= 65535 or any(symbol in repository for symbol in '"<&'):
        raise ValueError('Invalid TCP repository address')
    return dict(host=host.removeprefix('[').removesuffix(']'), port=port, repository=repository)


def tcp_response_header(header):
    rows = header.replace('\r', '').split('\n')
    if not re.fullmatch(r'HTTP/1\.[01] [0-9]{3}(?: .*)?', rows[0]):
        raise ValueError('Invalid TCP status line')
    code = int(rows[0].split()[1])
    length = None
    for row in rows[1:]:
        if not row:
            continue
        key, separator, value = row.partition(':')
        if not separator:
            raise ValueError('Invalid TCP header field')
        key, value = key.strip().lower(), value.strip()
        if key == 'content-length':
            if length is not None or not re.fullmatch(r'[0-9]{1,19}', value):
                raise ValueError('Invalid Content-Length')
            length = int(value)
        if key == 'transfer-encoding' or key == 'content-encoding' and value.lower() != 'identity':
            raise ValueError('Unsupported TCP response encoding')
    if length is None:
        raise ValueError('Missing response Content-Length')
    return code, length


def _receive_request(url, open_request, size, method, write, response_budget, *,
                     require_success=False, timeout=60, disk_backed=False):
    _check_request_size(size, disk_backed=disk_backed)
    parts = urlsplit(url)
    if parts.scheme not in ('tcp','http','https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('Invalid repository transport URL')
    count = 0; digest = hashlib.sha256()
    counter = received_counter.get()
    started_at=datetime.now(timezone.utc)
    started=time.monotonic();code=None;length=None;completed=False
    def check_header():
        if require_success and code!=200:raise RepositoryHTTPError(code, method)
        if response_budget is not None and length is not None and length>response_budget:
            raise TransferLimitError(f'Response Content-Length {length} exceeds message_bytes {response_budget}')

    def copy(source, remaining=None):
        nonlocal count
        while remaining is None or remaining:
            chunk = source.read(CHUNK if remaining is None else min(CHUNK,remaining))
            if not chunk:
                if remaining: raise ValueError('Truncated repository response')
                break
            count += len(chunk)
            if counter is not None:
                counter(len(chunk))
            if response_budget is not None and count>response_budget:raise TransferLimitError('Response exceeds message byte limit')
            write(chunk)
            digest.update(chunk)
            if remaining is not None: remaining -= len(chunk)
    try:
        with open_request() as request:
            if parts.scheme == 'tcp':
                address = tcp_parameters(url)
                with socket.create_connection((address['host'], address['port']), timeout=timeout) as sock:
                    with sock.makefile('rb') as source:
                        if source.read(5) != bytes.fromhex('53f5c61a7b'): raise ValueError('Invalid repository TCP greeting')
                        sock.sendall(('POST / HTTP/1.1\r\nContent-Type: application/xml\r\nContent-Length: '+str(size)+'\r\n\r\n').encode())
                        for chunk in request: sock.sendall(chunk)
                        sock.sendall(END)
                        header = bytearray()
                        while not header.endswith(b'\r\n\r\n'):
                            chunk = source.read(1)
                            if not chunk: raise ValueError('Truncated TCP response header')
                            header += chunk
                            if len(header) > 65536: raise ValueError('Oversized TCP response header')
                        code, length = tcp_response_header(header.decode('ascii'))
                        check_header()
                        copy(source,length)
                        if source.read(4) != END: raise ValueError('Invalid TCP end marker')
            else:
                connection = (http.client.HTTPSConnection if parts.scheme=='https' else http.client.HTTPConnection)(parts.hostname,parts.port,timeout=timeout)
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
        if method and isinstance(error,ValueError) and not isinstance(error,RepositoryHTTPError):
            kind = TransferLimitError if isinstance(error,TransferLimitError) else ValueError
            raise kind('RPC '+method+': '+str(error)) from None
        raise
    finally:
        trace_rpc(dict(rpc=method or 'unknown',request_bytes=size,response_code=code,
                       started_at=started_at.isoformat(),finished_at=datetime.now(timezone.utc).isoformat(),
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
    from xml.etree import ElementTree as ET
    output=Path(output)
    wanted={str(uuid.UUID(value)) for value in object_ids}
    if not wanted or len(wanted)!=len(object_ids) or len(wanted)>1000:raise ValueError('Invalid descriptor selector')
    if output.exists():raise ValueError('Descriptor output already exists')
    rows = []
    read_selected_objects(xml_file, wanted, rows.append)
    root=ET.Element('{'+NS+'}call_return');group=ET.SubElement(root,'{'+NS+'}objects');group.extend(rows)
    raw=ET.tostring(root,encoding='utf-8')
    if len(raw)>limits.get('message_bytes'):raise ValueError('Selected descriptor XML exceeds message byte limit')
    with output.open('xb') as destination:destination.write(raw)
    return dict(file=str(output.resolve()),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),objects=len(rows))


def read_selected_objects(xml_file, wanted, consume):
    """Scan once and pass only requested version-object rows to the caller."""
    from xml.etree import ElementTree as ET
    xml_file=Path(xml_file)
    if xml_file.stat().st_size>limits.get('message_bytes'):raise ValueError('XML response exceeds message byte limit')
    stack=[];nodes=[];row=None;row_bytes=0;seen=set();maps=0;paths=[];matches=[]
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
                    seen.add(key);consume(row)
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
    trace_rpc(dict(rpc='versionObjectsSelect',source_bytes=consumed,selected_rows=len(seen),wanted_count=len(wanted),schema_paths=paths,matched_paths=matches))


def _extract_storage(xml_file, output, context, *, snapshot=False, validate_storage=True):
    xml_file=Path(xml_file)
    xml_budget=limits.get('message_bytes') if context else limits.overrides().get('message_bytes')
    if xml_budget is not None and xml_file.stat().st_size>xml_budget:
        raise ValueError('XML response exceeds message byte limit')
    with storage_decoder(output,context=context,snapshot=snapshot,validate_storage=validate_storage) as (feed,result), xml_file.open('rb') as source:
        consumed=0
        for chunk in iter(lambda:source.read(CHUNK),b''):
            consumed+=len(chunk)
            if xml_budget is not None and consumed>xml_budget:
                raise ValueError('XML response exceeds message byte limit')
            feed(chunk)
    return result


@contextmanager
def storage_decoder(output, *, context=False, snapshot=False, expected_version=None, validate_storage=True,
                    context_target=None):
    output=Path(output)
    storage_budget=limits.get('storage_bytes') if context or snapshot else limits.overrides().get('storage_bytes')
    if output.exists(): raise ValueError('Version output already exists')
    temporary = output.with_name(output.name+'.'+uuid.uuid4().hex+'.tmp')
    stack=[]; pending=''; padded=False; found=0; results=0; count=0; digest=hashlib.sha256()
    errors=[]
    space=None if context and context_target is None else OutputSpace(temporary.parent)
    result={}
    owned=False
    parser=expat.ParserCreate(namespace_separator='|')
    # Designer wraps base64 into short lines. Aggregate character callbacks so
    # CR/LF do not cause millions of tiny Python decoder calls on large replies.
    parser.buffer_text=True;parser.buffer_size=CHUNK
    field='data' if snapshot else 'file'
    envelope=('snapshots',) if snapshot else ('info','result')
    incomplete={'required','missing','changed','unprocessed','added','moved'}
    version_fields={
        ('info','verNum'): 'number',
        ('info','rootID'): 'root_id',
        ('info','version','verNum'): 'version_number',
        ('info','version','versionID'): 'version_id',
        ('info','info','verNum'): 'info_number',
        ('info','info','versionID'): 'info_id',
    } if expected_version is not None else {}
    version_values={}
    delta_fields={}
    delta_number=''
    removed=set()
    removal_row={}

    def removal_field(path, attrs):
        if path==('removed','value'):
            removal_row.clear()
            if not attrs:return
            field='compact'
        elif 'compact' in removal_row:
            raise ValueError('Nested element in updateInfo removal UUID')
        elif path==('removed','value','first'):
            field='key'
        elif path==('removed','value','second','_super','id'):
            field='id'
        elif path==('removed','value','second','removed'):
            field='removed'
        elif path[:3]==('removed','value','second'):
            return
        else:
            raise ValueError('Invalid updateInfo deletion list')
        if field in removal_row or set(attrs)!={'value'}:
            raise ValueError('Invalid updateInfo removal field')
        removal_row[field]=attrs['value']

    def finish_removal():
        if 'compact' in removal_row:
            oid=uuid.UUID(removal_row['compact'])
        else:
            if (set(removal_row)!={'key','id','removed'} or removal_row['removed'] not in ('true','1')
                    or uuid.UUID(removal_row['key'])!=uuid.UUID(removal_row['id'])):
                raise ValueError('Invalid updateInfo removal descriptor')
            oid=uuid.UUID(removal_row['key'])
        if not oid.int or str(oid) in removed:raise ValueError('Invalid or duplicate updateInfo removal')
        removed.add(str(oid))
    try:
        with temporary.open('xb',buffering=0) as destination:
            owned=True
            def start(name, attrs):
                nonlocal found,results
                if not name.startswith(NS+'|'): raise ValueError('Invalid repository XML namespace')
                local=name.split('|',1)[1]; stack.append(local)
                if len(stack)>64:raise ValueError('Excessive repository XML nesting')
                if len(stack)==1 and local!='call_return': raise ValueError('Repository did not return call_return')
                if len(stack)==2 and local in envelope: results+=1
                if context_target is not None:
                    suffix=tuple(stack[1:])
                    if suffix[:2]==('info','verNum') and (len(suffix)>2 or attrs.keys()-{'value'}):
                        raise ValueError('Invalid updateInfo version number')
                    if suffix in (('info','versionID'),('info','verNum'),('removed',)):
                        if local in delta_fields:raise ValueError('Duplicate updateInfo delta field')
                        delta_fields[local]=attrs.get('value')
                    if suffix[:1]==('removed',) and len(suffix)>1:
                        removal_field(suffix,attrs)
                if version_fields:
                    key=version_fields.get(tuple(stack[1:]))
                    if key is not None:
                        if key in version_values or 'value' not in attrs:
                            raise ValueError('Invalid historical version metadata')
                        version_values[key]=attrs['value']
                    if stack==['call_return','ok'] and attrs.get('value') not in ('true','1'):
                        raise ValueError('Repository rejected historical version request')
                if context and local=='ok' and attrs.get('value','true') not in ('true','1'):
                    raise ValueError('Repository rejected context request')
                if snapshot and len(stack)==2 and local=='ok' and attrs.get('value','true') not in ('true','1'):
                    raise ValueError('Repository rejected snapshot request')
                if local in ('exc','exception') and attrs.get('value','').strip():
                    raise ValueError('Repository returned an exception')
                if snapshot and local=='value' and len(stack)==4 and stack[2] in incomplete:
                    raise ValueError('Repository snapshot is incomplete')
                if local==field and (not snapshot or stack[1:2]==['snapshots']):
                    valid=len(stack)==2 if context else len(stack)==3 and stack[1] in envelope
                    if not valid or found: raise ValueError('Invalid or duplicate version file element')
                    found+=1
                elif field in stack[:-1] and (not snapshot or stack[1:2]==['snapshots']):
                    raise ValueError('Nested element in base64 data')
            def characters(value):
                nonlocal pending,padded,count,delta_number
                if context_target is not None and stack==['call_return','info','verNum']:
                    if len(delta_number)+len(value)>64:
                        raise ValueError('Oversized updateInfo version number')
                    delta_number+=value
                if context_target is not None and stack[1:2]==['removed'] and value.strip():
                    raise ValueError('Invalid updateInfo removal text')
                if stack[-1:] == [field] and (len(stack)==2 if context else len(stack)==3 and stack[1] in envelope):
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
                    if storage_budget is not None and count>storage_budget:raise TransferLimitError('Decoded storage exceeds byte limit')
                    if space is not None:space.consume(len(raw))
                    if destination.write(raw)!=len(raw):raise ValueError('Incomplete write of decoded storage')
                    digest.update(raw)
                elif any(name in ('exc','exception') for name in stack) and value.strip():
                    if validate_storage:
                        raise ValueError('Repository returned an exception')
                    errors.append(value)
            def end(name):
                if stack[-1]==field and pending: raise ValueError('Incomplete base64 data')
                if context_target is not None and stack==['call_return','removed','value']:
                    finish_removal()
                stack.pop()
            def forbidden(*args): raise ValueError('DTD and entity declarations are forbidden')
            parser.StartElementHandler=start;parser.EndElementHandler=end;parser.CharacterDataHandler=characters
            parser.StartDoctypeDeclHandler=forbidden;parser.EntityDeclHandler=forbidden;parser.ExternalEntityRefHandler=forbidden
            def feed(chunk):
                try:parser.Parse(chunk,False)
                except expat.ExpatError:raise ValueError('Malformed repository response XML') from None

            yield feed,result
            parser.Parse(b'',True)
            if errors:
                try:
                    message=base64.b64decode(''.join(''.join(errors).split()),validate=True).decode('utf-8-sig')
                except (ValueError,UnicodeError):
                    raise ValueError('Invalid repository exception') from None
                raise ValueError(message or 'Repository returned an exception')
            if found!=1 or (results!=1 and (validate_storage or not context)):
                raise ValueError('Missing or duplicate version result')
            if context_target is not None:
                number,identifier=context_target
                if (set(delta_fields)!={'versionID','verNum','removed'}
                        or numeric_value(delta_fields['verNum'],delta_number)!=str(number)
                        or delta_fields['versionID']!=identifier):
                    raise ValueError('updateInfo delta does not match the pinned target')
            if version_fields:
                number,identifier=expected_version
                if (set(version_values)!=set(version_fields.values())
                        or any(version_values[key]!=str(number) for key in ('number','version_number','info_number'))
                        or any(uuid.UUID(version_values[key])!=uuid.UUID(identifier) for key in ('version_id','info_id'))):
                    raise ValueError('Historical version metadata does not match the requested version')
                root_id=str(uuid.UUID(version_values['root_id']))
        if validate_storage and (count or context_target is None):
            FileStorage(temporary)  # Index, every record and whole-file checksum before publication.
        publish_new(temporary,output)
        result.update(file=str(output.resolve()),bytes=count,sha256=digest.hexdigest())
        if version_fields:result['root_id']=root_id
        if context_target is not None:result['removed']=sorted(removed)
    except expat.ExpatError:
        raise ValueError('Malformed repository response XML') from None
    except OSError as error:
        if error.errno in (errno.ENOSPC,getattr(errno,'EDQUOT',errno.ENOSPC)) or getattr(error,'winerror',None)==112:
            raise ValueError('Insufficient disk space for decoded storage') from None
        raise
    finally:
        if owned:temporary.unlink(missing_ok=True)


def numeric_value(attribute, text):
    """Read one unambiguous numeric field from either CRS wire format."""
    text = (text or '').strip()
    if attribute is not None:
        if text:
            raise ValueError('Ambiguous repository number')
        return attribute
    if not re.fullmatch(r'[0-9]{1,19}', text):
        raise ValueError('Invalid repository number')
    return text


def inspect_xml(path, target=None, *, statistics=False, object_ids=None, versions_only=False):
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
    version_path = ['call_return', 'statMap', 'value', 'second', 'verNum']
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
        if name in ('exc','exception') and attrs.get('value','').strip():
            raise ValueError('Repository returned an exception')
        if statistics and stack==['call_return','ok'] and attrs.get('value','true') not in ('true','1'):
            raise ValueError('Repository rejected statistics request')
        if stack==['call_return','statMap']:
            maps+=1
            if statistics and maps>1:raise ValueError('Duplicate statistics map')
        if not selecting:return
        if 'version_text' in row:raise ValueError('Nested statistics version')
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
                if 'version' in row:raise ValueError('Duplicate statistics version')
                row['version_attribute']=attrs.get('value')
                row['version_text']=''
            elif name=='revised':row['captured']=value.lower()=='true'
            elif name=='revisorID':row['user']=value
            elif name=='reviseDate':row['capture_date']=value
    def text(value):
        if selecting and stack==version_path:
            if len(row['version_text'])+len(value)>64:raise ValueError('Oversized statistics version')
            row['version_text']+=value
        if root=='call_exception' or any(n in ('exc','exception') for n in stack):errors.append(value)
    def number(value, complete=False):
        version=value.get('version')
        if version is not None and (not version.is_finite() or abs(version)>2**63-1):
            raise ValueError('Invalid object version')
        if complete and (version is None or version!=version.to_integral_value()):
            raise ValueError('Missing/noninteger statistics version')
        return None if version is None else int(version) if version==version.to_integral_value() else float(version)
    def end(name):
        nonlocal found
        if selecting and stack==version_path:
            raw=numeric_value(row.pop('version_attribute'),row.pop('version_text'))
            try:row['version']=Decimal(raw)
            except InvalidOperation:raise ValueError('Invalid object version') from None
            if not row['version'].is_finite():raise ValueError('Invalid object version')
        if selecting and stack==['call_return','statMap','value']:
            if statistics and not row.get('id'):raise ValueError('Missing statistics object ID')
            if selected(row.get('id')):
                if statistics:rows[row['id']]=number(row,True) if versions_only else dict(row)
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
        value['version']=number(value,complete)
        value.setdefault('captured',False);value.setdefault('user','');value.setdefault('capture_date','')
        return value
    if statistics:
        if maps!=1:raise ValueError('Missing statistics map')
        if versions_only:return dict(versions=rows)
        result=[]
        for value in rows.values():
            value=finish(value,True);value['date_token']='@'+value.pop('capture_date');result.append(value)
        return dict(states=result)
    if found is not None:finish(found)
    return dict(found=found is not None,state=found)


def inspect_typed_statistics(request):
    """Keep the original single-object and full-map results at the OneScript boundary."""
    mode, path = request['mode'], request['xml_file']
    if mode == 'xml-object-version':
        value = inspect_xml(path, request['object_id'])['state']
        number = value['version'] if value is not None else None
        if type(number) is not int or number <= 0:
            raise ValueError('Сервер не вернул положительный целый номер версии объекта.')
        return dict(version=number)
    if mode == 'xml-object-captured':
        value = inspect_xml(path, request['object_id'])['state']
        return dict(captured=bool(value and value['captured'] and value['user'].lower() == request['user'].lower()))
    object_ids = request.get('object_ids')
    if object_ids is not None and len(object_ids) == 1:
        value = inspect_xml(path, object_ids[0])['state']
        if value is not None:
            value['date_token'] = '@'+value.pop('capture_date')
        return dict(states=[] if value is None else [value])
    states = inspect_xml(path, statistics=True)['states']
    if object_ids is not None:
        wanted = {str(uuid.UUID(value)) for value in object_ids}
        states = [state for state in states if state['id'] in wanted]
    return dict(states=states)


def run(request):
    if request['mode']=='tcp-parameters':
        return tcp_parameters(request['url'])
    if request['mode']=='tcp-header':
        code, length = tcp_response_header(request['header'])
        if length > limits.get('message_bytes'):
            raise TransferLimitError('Response exceeds message byte limit')
        return dict(code=code, length=length)
    if request['mode']=='xml-objects':return select_objects(request['xml_file'],request['output_file'],request['object_ids'])
    if request['mode']=='xml-statistics-many':return inspect_xml(request['xml_file'],statistics=True,object_ids=request.get('object_ids'))
    if request['mode'] in ('xml-check','xml-statistics'):
        return inspect_xml(request['xml_file'],request.get('object_id') if request['mode']=='xml-statistics' else None)
    if request['mode'] in ('xml-states', 'xml-object-version', 'xml-object-captured'):
        return inspect_typed_statistics(request)
    if request['mode']=='xml-report':
        from crs_tools.repository import repository_reply_tree

        return repository_reply_tree.read(request['xml_file'])
    if request['mode']=='xml-storage':
        kind = request['kind']
        if kind not in ('version', 'context', 'snapshot'):
            raise ValueError('Unknown repository storage reply')
        return _extract_storage(request['xml_file'], request['output_file'], kind=='context',
                                snapshot=kind=='snapshot', validate_storage=False)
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
