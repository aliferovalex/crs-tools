"""Durable per-object commit events and read-only snapshot reconstruction."""
import os

from crs_tools.formats import commit_json
from crs_tools.changes import preparation_journal as journal
from crs_tools.runtime import resource_limits as limits


EVENTS = 'journal.events.jsonl'
MAX_EVENT_BYTES = 64 * 1024


def stamp(info):
    return info.st_size,info.st_mtime_ns,info.st_ino


def validate_event(event):
    fields = {'revision','previous','state'}
    if 'capture' in event:
        fields.update(('capture','ordered','intent'))
    if set(event)!=fields:
        raise ValueError('Invalid commit journal event fields')
    if event['state'] not in journal.PHASES:
        raise ValueError('Invalid commit journal state')
    row = event.get('capture')
    ordered = event.get('ordered',False)
    intent = event.get('intent')
    if type(ordered) is not bool or 'capture' in event and row is None:
        raise ValueError('Invalid commit journal capture event')
    if row is None:
        return None
    if not isinstance(row,dict) or set(row)!={'id','new','date','version'}:
        raise ValueError('Invalid commit journal capture')
    oid = journal.capture_id(row)
    if oid != row['id'] or ordered and not row['new']:
        raise ValueError('Invalid commit journal capture identity')
    if intent is not None and (intent not in ('capture','release') or not row['new']):
        raise ValueError('Invalid commit journal write intent')
    if intent=='capture' and (not ordered or row['date']):
        raise ValueError('Invalid commit journal acquisition intent')
    if intent=='release' and (ordered or not row['date']):
        raise ValueError('Invalid commit journal release intent')
    return oid


class EventWriter:
    def __init__(self, directory, plan_sha256, owner_pid, snapshot):
        header = directory/'journal.json'
        self.path = directory/EVENTS
        self.revision = 0
        self.failed = False
        self.space = limits.OutputSpace(directory,purpose='commit journal')
        journal.validate(snapshot)
        if snapshot['captures'] or snapshot['order']:
            raise ValueError('Invalid initial commit journal snapshot')
        owner=journal.process_identity(owner_pid)
        if owner is None:
            raise ValueError('Cannot identify commit process')
        data = dict(schema=2,revision=0,owner=owner,plan_sha256=plan_sha256,snapshot=snapshot)
        lock_dir=directory/'journal-lock'
        lock_dir.mkdir(exist_ok=True)
        with journal.locked(lock_dir):
            if header.exists() or self.path.exists():
                raise ValueError('Commit journal already exists')
            with self.path.open('xb') as stream:
                os.fsync(stream.fileno())
            self.file_stamp = stamp(self.path.stat())
            commit_json.write_sealed(header,data)
        self.previous = commit_json.canonical_hash(data)

    @classmethod
    def resume(cls, directory, data, plan_sha256):
        """Resume a verified event chain while the caller owns the operation lock."""
        if data['schema']!=2:
            raise ValueError('Capture cleanup requires a versioned commit event journal')
        report,previous,file_stamp,send_recorded=read_events(directory,data,plan_sha256,cursor=True)
        writer=cls.__new__(cls)
        writer.path=directory/EVENTS
        writer.space=limits.OutputSpace(directory,purpose='commit journal')
        writer.revision=report['revision']
        writer.previous=previous
        writer.file_stamp=file_stamp
        writer.failed=False
        return writer,report['snapshot'],send_recorded

    def append(self, state, capture=None, *, ordered=False, intent=None):
        if self.failed:
            raise ValueError('Commit journal is unavailable after a write failure')
        if capture is None and (ordered or intent is not None):
            raise ValueError('Commit journal event requires a capture')
        event = dict(revision=self.revision+1,previous=self.previous,state=state)
        if capture is not None:
            event.update(capture=capture,ordered=ordered,intent=intent)
        validate_event(event)
        digest = journal.digest(journal.encoded(event))
        raw = journal.encoded(dict(data=event,sha256=digest))+b'\n'
        if len(raw)>MAX_EVENT_BYTES:
            raise ValueError('Oversized commit journal event')
        self.failed = True
        self.space.consume(len(raw))
        if self.path.is_symlink():
            raise ValueError('Unsafe commit journal event file')
        with self.path.open('r+b') as stream:
            if stamp(os.fstat(stream.fileno()))!=self.file_stamp:
                raise ValueError('Commit journal changed during execution')
            stream.seek(0,os.SEEK_END)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        actual = stamp(self.path.stat())
        if actual[0]!=self.file_stamp[0]+len(raw) or actual[2]!=self.file_stamp[2]:
            raise ValueError('Commit journal changed during execution')
        self.file_stamp = actual
        self.revision = event['revision']
        self.previous = digest
        self.failed = False


def read_events(operation, data, plan_sha256, *, cursor=False):
    """Rebuild the last complete prefix, even if a writer stopped mid-frame."""
    if data['plan_sha256']!=plan_sha256 or data['revision']!=0:
        raise ValueError('Commit journal belongs to another approved plan')
    snapshot = dict(data['snapshot'])
    if snapshot['captures'] or snapshot['order']:
        raise ValueError('Invalid initial commit journal snapshot')
    path = operation/EVENTS
    if path.is_symlink():
        raise ValueError('Unsafe commit journal event file')
    previous = commit_json.canonical_hash(data)
    captures = {};order = {};pending = {}
    revision = 0
    incomplete = False
    send_recorded = False
    with path.open('rb') as stream:
        initial=stamp(os.fstat(stream.fileno()))
        remaining=initial[0]
        while remaining:
            raw = stream.readline(min(remaining,MAX_EVENT_BYTES+1))
            if len(raw)>MAX_EVENT_BYTES:
                raise ValueError('Oversized commit journal event')
            if not raw.endswith(b'\n'):
                incomplete = True
                break
            remaining -= len(raw)
            envelope = commit_json.decode(raw)
            if not isinstance(envelope,dict) or set(envelope)!={'data','sha256'} or not isinstance(envelope['data'],dict):
                raise ValueError('Invalid commit journal event')
            event = envelope['data']
            digest = journal.digest(journal.encoded(event))
            if (envelope['sha256']!=digest or event.get('previous')!=previous
                    or type(event.get('revision')) is not int or event['revision']!=revision+1):
                raise ValueError('Commit journal event chain mismatch')
            oid = validate_event(event)
            if oid is not None:
                row = event['capture']
                if event['ordered']:
                    if oid in captures:
                        raise ValueError('Duplicate commit journal order entry')
                    order[oid]=None
                if row['new'] and oid not in order:
                    raise ValueError('Commit journal capture has no acquisition event')
                captures[oid]=row
                if event['intent'] is None:
                    pending.pop(oid,None)
                else:
                    pending[oid]=event['intent']
            snapshot['state']=event['state']
            send_recorded=send_recorded or event['state']=='Отправка'
            revision+=1
            previous=digest
        if cursor and (incomplete or stamp(os.fstat(stream.fileno()))!=initial):
            raise ValueError('Cannot resume an incomplete or changing commit journal')
    snapshot.update(captures=list(captures.values()),order=list(order),pending=pending)
    journal.validate(snapshot)
    report=dict(data,revision=revision,snapshot=snapshot,incomplete_tail=incomplete)
    return (report,previous,initial,send_recorded) if cursor else report
