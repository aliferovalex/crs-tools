"""Atomic, versioned preparation journals; no repository mutation or credentials."""
import base64
import copy
from contextlib import contextmanager, nullcontext
import ctypes
import hashlib
from io import BytesIO
import json
import os
import stat
from pathlib import Path
import uuid

import repository_cache
import resource_limits as limits

MAX_PACKET=limits.DEFAULTS['packet_bytes']
PHASES={'Подготовка','Готово','НетИзменений','Отменено','ЗахватыНеОсвобождены',
        'Отправка','ИсходНеизвестен','Помещено','ПомещеноОсноваНеОбновлена','Восстановлено'}

def process_identity(pid):
    if os.name=='nt':
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:
            if ctypes.get_last_error()==87:return None
            raise ValueError('Cannot check preparation owner process')
        try:
            created=wintypes.FILETIME();exited=wintypes.FILETIME();system=wintypes.FILETIME();user=wintypes.FILETIME()
            kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
            kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
            status=wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle,ctypes.byref(status)) or status.value!=259:return None
            if not kernel.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(system),ctypes.byref(user)):raise ValueError('Cannot identify preparation owner process')
            return dict(pid=pid,born=(created.dwHighDateTime<<32)|created.dwLowDateTime)
        finally:kernel.CloseHandle(handle)
    try:
        text=Path('/proc/'+str(pid)+'/stat').read_text()
        fields=text[text.rfind(')')+2:].split()
        if fields[0]=='Z':return None
        return dict(pid=pid,born=int(fields[19]))
    except FileNotFoundError:return None

def alive(identity):return identity is not None and process_identity(identity['pid'])==identity

def digest(raw):return hashlib.sha256(raw).hexdigest()
def encoded(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
def atomic(path,value):
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('xb') as stream:stream.write(encoded(value));stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)

def locked(directory):
    return file_lock(directory/'write.lock', ValueError('Preparation journal is being written'))


@contextmanager
def file_lock(path, busy):
    # Keep the inode: unlinking a stale lock races with a new lock owner.
    # Kernel locks are released even when the writer is forcibly terminated.
    with path.open('a+b') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not os.path.samestat(info,path.lstat()):
            raise ValueError('Expected a private lock file')
        if stream.tell()==0:stream.write(b'\0');stream.flush()
        stream.seek(0)
        if os.name=='nt':
            import msvcrt
            acquire=lambda:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            release=lambda:msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            acquire=lambda:fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            release=lambda:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
        try:
            acquire()
        except OSError:raise busy from None
        try:yield
        finally:
            stream.seek(0);release()

def read(directory):
    path=directory/'state.json'
    if path.stat().st_size>4*1024*1024:raise ValueError('Preparation journal is oversized')
    envelope=json.loads(path.read_text(encoding='utf-8'))
    data=envelope['data']
    if envelope['sha256']!=digest(encoded(data)) or data['schema']!=1:raise ValueError('Preparation journal checksum/schema mismatch')
    if data['operation_id']!=directory.name:raise ValueError('Preparation journal identity mismatch')
    if 'packet_sha256' in data:
        packet=directory/'packet.bin'
        maximum = limits.get('packet_bytes', file_backed=True)
        if (packet.is_symlink() or not packet.is_file()
                or maximum is not None and packet.stat().st_size > maximum
                or limits.file_digest(packet) != data['packet_sha256']):
            raise ValueError('Preparation packet checksum mismatch')
    validate(data['snapshot'])
    return data

def write(directory,data):atomic(directory/'state.json',dict(data=data,sha256=digest(encoded(data))))


def save_packet(directory, record, source, size, maximum):
    """Stage exact bytes before publishing the digest in the state file."""
    if not size or maximum is not None and size > maximum:
        raise ValueError('Preparation packet is oversized/empty')
    packet = directory / 'packet.bin'
    if packet.is_symlink():
        raise ValueError('Invalid preparation packet path')
    previous = record.get('packet_sha256')
    checksum = hashlib.sha256()
    copied = 0
    space = limits.OutputSpace(directory, purpose='preparation packet')
    if previous is None:
        space.require(size)
    temporary = directory / ('packet.' + uuid.uuid4().hex + '.tmp')
    try:
        with (temporary.open('xb') if previous is None else nullcontext()) as output:
            for block in iter(lambda: source.read(1024 * 1024), b''):
                copied += len(block)
                if copied > size:
                    raise ValueError('Preparation packet changed while copying')
                checksum.update(block)
                if output is not None:
                    space.consume(len(block))
                    output.write(block)
            if copied != size:
                raise ValueError('Preparation packet changed while copying')
            verified = checksum.hexdigest()
            if previous is not None and previous != verified:
                raise ValueError('Preparation packet is immutable')
            if output is not None:
                output.flush()
                os.fsync(output.fileno())
        if previous is None:
            os.replace(temporary, packet)
        return verified
    finally:
        temporary.unlink(missing_ok=True)


def save_packet_file(directory, record, path):
    with Path(path).open('rb') as source:
        return save_packet(directory, record, source, os.fstat(source.fileno()).st_size,
                           limits.get('packet_bytes', file_backed=True))

def capture_id(row):
    oid=str(uuid.UUID(row['id']))
    if not isinstance(row['new'],bool) or not isinstance(row['version'],int):raise ValueError('Invalid preparation captures')
    if not isinstance(row['date'],str):raise ValueError('Invalid preparation capture date')
    return oid


def validate(snapshot):
    if snapshot['state'] not in PHASES:raise ValueError('Invalid preparation state')
    ids=set()
    for row in snapshot['captures']:
        oid=capture_id(row)
        if oid in ids:raise ValueError('Invalid preparation captures')
        ids.add(oid)
    if len(set(snapshot['order']))!=len(snapshot['order']) or not set(snapshot['order'])<=ids:raise ValueError('Invalid preparation capture order')
    for row in snapshot['created']:
        uuid.UUID(row['id'])
        if len(row['local'])!=40:raise ValueError('Invalid created-object version')
        bytes.fromhex(row['local'])


def public_snapshot(snapshot):
    result = copy.deepcopy(snapshot)
    for row in result['captures']:
        row['date_token'] = '@' + row.pop('date')
    return result


def binding(request,cache_directory):
    state,_,_=repository_cache.Cache(cache_directory).load()
    return dict(repository_id=state['repository_id'],root_id=state['root_id'],platform=state['platform'],user_id=str(uuid.UUID(request['user_id'])))

def run(request):
    owner=process_identity(os.getppid())
    if owner is None:raise ValueError('Cannot identify preparation caller')
    mode=request['mode']
    inline_packet = None
    if mode=='create':
        cache=Path(request['cache_directory']).resolve();bound=binding(request,cache)
        state,_,_=repository_cache.Cache(cache).load()
        if state['repository_version']!=request['snapshot']['version']:raise ValueError('Cache changed before preparation journal creation')
        validate(request['snapshot'])
        directory=cache/'preparations'/uuid.uuid4().hex;directory.mkdir(parents=True)
        data=dict(schema=1,operation_id=directory.name,revision=0,owner=owner,binding=bound,cache_directory=str(cache),snapshot=request['snapshot'])
        with locked(directory):write(directory,data)
    else:
        directory=Path(request['directory']).resolve()
        if len(directory.name)!=32 or any(c not in '0123456789abcdef' for c in directory.name):raise ValueError('Invalid preparation directory')
        with locked(directory):
            data=read(directory)
            if directory.parent!=Path(data['cache_directory'])/'preparations':raise ValueError('Preparation directory differs from its cache')
            if mode=='claim':
                expected=binding(request,data['cache_directory'])
                if (data['binding'] != expected or repository_cache.identity(request) != expected['repository_id']
                        or request['platform'] != expected['platform']):
                    raise ValueError('Preparation belongs to another repository/platform/user')
                if alive(data['owner']):raise ValueError('Preparation owner process is still running')
                if 'packet_sha256' in data and not request.get('file_backed'):
                    packet = directory / 'packet.bin'
                    if packet.stat().st_size > limits.get('packet_bytes', MAX_PACKET):
                        raise ValueError('Use file-backed recovery for this preparation packet')
                    inline_packet = base64.b64encode(packet.read_bytes()).decode()
                data['owner']=owner
                phase=data['snapshot']['state']
                if phase=='Отправка':data['snapshot']['state']='ИсходНеизвестен'
                elif phase in ('Готово','Подготовка','НетИзменений'):data['snapshot']['state']='Восстановлено'
            elif mode=='save':
                if data['owner']!=owner or request['revision']!=data['revision']:raise ValueError('Preparation journal changed or has another owner')
                validate(request['snapshot']);data['snapshot']=request['snapshot']
                if request.get('packet_file'):
                    data['packet_sha256'] = save_packet_file(directory, data, request['packet_file'])
                elif request.get('packet'):
                    raw=base64.b64decode(request['packet'],validate=True)
                    data['packet_sha256'] = save_packet(directory, data, BytesIO(raw), len(raw),
                                                        limits.get('packet_bytes', MAX_PACKET))
            else:raise ValueError('Unknown preparation journal mode')
            data['revision']+=1;write(directory,data)
    result=dict(directory=str(directory),revision=data['revision'],snapshot=data['snapshot'],binding=data['binding'],cache_directory=data['cache_directory'])
    if mode=='claim':
        # OneScript coerces ISO JSON strings to dates; preserve the raw token.
        result['snapshot']=public_snapshot(data['snapshot'])
    if mode=='claim' and 'packet_sha256' in data:
        if request.get('file_backed'):
            result.update(packet_file=str(directory / 'packet.bin'), packet_sha256=data['packet_sha256'])
        else:
            result['packet'] = inline_packet
    return result

if __name__=='__main__':
    from serializer_cli import run as cli
    cli(run)
