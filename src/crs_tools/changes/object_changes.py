"""Lossless native snapshot comparison; unknown streams remain opaque."""
import base64
import difflib
import hashlib
import struct
import uuid
from crs_tools.repository import external_data
from crs_tools.formats import native_metadata as s
from crs_tools.repository import repository_metadata
from crs_tools.changes import xml_compare

MAX_DIFF_TEXT = 512 * 1024


def stream_manifest(request):
    oid = str(uuid.UUID(request['object_id']))
    raw = s.decode_storage(request['snapshot'])
    index=external_data.version_index(raw)
    _,docs,_,_=next(external_data.iter_native(index,{oid},partial_externals=not request.get('complete',False),
                                              stream_filter=lambda *_:False))
    m=docs[0]
    refs = repository_metadata.stream_versions(m)
    return dict(streams=[dict(name=name, version=version)
                         for name, version in sorted(refs.items())],
                original=repository_metadata.exposed_version(m,7),local=repository_metadata.exposed_version(m,8))


def text_diff_lines(before, after, name, *, before_name=None):
    lines = difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                 fromfile='before/'+(before_name or name), tofile='after/'+name)
    # difflib leaves unterminated source lines unterminated too. Preserve that
    # fact explicitly, otherwise the removed/added lines run into one another.
    for line in lines:
        yield line if line.endswith('\n') else line+'\n\\ No newline at end of file\n'


def text_diff(before, after, name, *, before_name=None):
    return ''.join(text_diff_lines(before,after,name,before_name=before_name))


def unavailable_source_note(name,proof):
    return ('Original XML unavailable for '+proof.get('source_path',name)+'. Whole replacement of native stream '+proof['stream']
            +' (version '+proof['version']+', SHA-256 '+proof['sha256']+').\n')


def file_diff_lines(before,after,name,*,before_name=None):
    if before==after:return iter(())
    if xml_compare.opaque_companion(name):return None
    try:
        left=before.decode('utf-8-sig');right=after.decode('utf-8-sig')
        for value in (left,right):
            if any(ord(c)<32 and c not in '\r\n\t' for c in value):return None
    except UnicodeDecodeError:
        return None
    return text_diff_lines(left.replace('\r\n','\n'),right.replace('\r\n','\n'),name,before_name=before_name)


def rename_header(before_name,name):
    return 'diff --git before/'+before_name+' after/'+name+'\nrename from '+before_name+'\nrename to '+name+'\n'


def file_diff(before,after,name,*,before_name=None,deleted=False,added=False):
    """Review complete text files; opaque binary payloads get a file-level marker."""
    lines=file_diff_lines(before,after,name,before_name=before_name)
    header='deleted file '+name+'\n' if deleted else ''
    if added:header='added file '+name+'\n'
    if before_name and before_name!=name:
        header=rename_header(before_name,name)
    if lines is None and (added or deleted):return header
    return header+('Binary file '+name+' changed\n' if lines is None else ''.join(lines))


def file_origins(moves,targets,replacements=()):
    """Map relocated targets to sources. A vacated path reused as a new file has no source."""
    origins={new:old for old,new in moves.items()}
    origins.update((old,None) for old in moves.keys()-origins.keys() if old in targets)
    for name in replacements:
        if name not in targets or name in origins or name in moves:
            raise ValueError('Invalid file replacement in verified review: '+name)
        origins[name]=None
    return origins


def review_paths(changed,deleted,origins,targets,native_changes,*,sources=()):
    """Pair targets with their own sources, resolving a swap exactly one hop."""
    moves={old:new for new,old in origins.items() if old is not None}
    deleted=set(deleted)
    removed={old for old in deleted if moves.get(old) not in targets}
    # A dropped member can have its old path occupied by an incoming move.
    removed.update(old for old,new in moves.items() if new not in targets and old in targets and old in origins)
    # An incoming move may also replace a deleted owner's file.
    removed.update(name for name in origins if name in sources and name not in moves)
    visible=set(changed)-native_changes.keys()-deleted
    visible.update(name for name in native_changes if name in origins and name in targets)
    for name in sorted(visible|removed):
        if name in removed:yield name,name,True
        if name in visible:yield name,origins.get(name,name),False


def record_move(review,prior,name,before,after):
    """Remember the comparison made against the actual source while rendering a sparse diff."""
    if prior and prior!=name:
        review.setdefault('file_moves',{})[name]=dict(previous_path=prior,
            content_changed=not xml_compare.file_equal(name,before,after))


def native_file_changes(bindings,changed,unchanged):
    """Choose one visible path per changed record with unchanged whole files."""
    text_changes=set()
    native_changes={}
    candidates=((name,key) for name,key in bindings.items() if key in changed)
    for name,key in sorted(candidates,key=lambda row:(row[0].count('/'),row[0])):
        if not unchanged(name):
            text_changes.add(key)
        else:
            native_changes.setdefault(key,name)
    return {name:key for key,name in native_changes.items() if key not in text_changes}


def native_file_note(name,key):
    return 'Native record changed: '+name+' ['+key+']\n'


def snapshot(encoded, oid):
    data = encoded if isinstance(encoded, external_data.VersionIndex) else s.decode_storage(encoded)
    row = external_data.extract(data, oid)
    streams = {'$body': s.inflate(base64.b64decode(row['data'], validate=True))}
    for stream in row['externals']:
        streams[stream['name']] = s.inflate(base64.b64decode(stream['data'], validate=True))
    return row, streams


def value(raw, *, include_payloads=True):
    if raw is None:
        return None
    result = dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    if include_payloads:
        result['data'] = base64.b64encode(raw).decode('ascii')
    try:
        text = raw.decode('utf-8-sig')
        if any(ord(c) < 32 and c not in '\r\n\t' for c in text):
            raise ValueError('Binary control characters')
        result.update(format='text', text=text)
    except (UnicodeDecodeError, ValueError):
        result['format'] = 'binary'
    return result


def comparison_record(before, after, name, *, include_payloads):
    a = value(before, include_payloads=include_payloads)
    b = value(after, include_payloads=include_payloads)
    row = dict(before=a, after=b, action='create' if a is None else 'delete' if b is None else 'modify')
    sides = [side for side in (a, b) if side is not None]
    if all(side['format'] == 'text' for side in sides):
        if sum(side['size'] for side in sides) <= MAX_DIFF_TEXT:
            row['diff'] = text_diff(a['text'] if a else '', b['text'] if b else '', name)
        else:
            row['diff_omitted'] = 'text_size_limit'
    if not include_payloads:
        for side in sides:
            side.pop('text', None)
    return row


def _module_routes(metadata):
    from crs_tools.metadata import metadata_identifiers, native_streams
    kind = metadata_identifiers.class_labels().get(metadata['class_id'])
    if not kind:
        return {}
    try:
        routes = native_streams.routes(kind)
    except ValueError:
        return {}  # Unknown object layouts retain their opaque comparison.
    return {metadata['object_id'] + suffix: rule for suffix, rule in routes.items()
            if rule['codec'] in ('Module', 'ManagedForm')}


def _bsl(rule, before, after):
    """Compare only proven module slots. Never treat an unreadable side as absent."""
    from crs_tools.exports import export_coverage
    from crs_tools.metadata.native_streams import FORM_MODULE_SUFFIX
    from crs_tools.runtime import resource_limits

    form = rule['codec'] == 'ManagedForm'
    path = FORM_MODULE_SUFFIX.lstrip('/') if form else rule['path']
    read = export_coverage._form_module if form else export_coverage._module
    texts = []
    for side, raw in (('before', before), ('after', after)):
        if raw is None:
            texts.append('')
            continue
        try:
            text = read(raw)
        except (ValueError, EOFError, IndexError, OverflowError, OSError, struct.error):
            text = None
        if text is None or any(ord(c) < 32 and c not in '\r\n\t' for c in text):
            return dict(path=path, status='unavailable', side=side, reason='unsupported_module')
        if len(text.encode('utf-8')) > resource_limits.get('module_bytes'):
            return dict(path=path, status='unavailable', side=side, reason='module_bytes')
        texts.append(text.replace('\r\n', '\n'))
    left, right = texts
    result = dict(path=path, status='available', text_changed=left != right)
    if left != right:
        if sum(len(t.encode('utf-8')) for t in texts) > MAX_DIFF_TEXT:
            result['diff_omitted'] = 'text_size_limit'
        else:
            result['diff'] = text_diff(left, right, path)
    return result


def compare(request, *, module_diffs=False):
    oid = str(uuid.UUID(request['object_id']))
    before, after = request.get('before'), request.get('after')
    if before is None and after is None:
        raise ValueError('At least one complete snapshot is required')
    old_meta, old = snapshot(before, oid) if before is not None else (None, {})
    new_meta, new = snapshot(after, oid) if after is not None else (None, {})
    if old_meta and new_meta and old_meta['class_id'] != new_meta['class_id']:
        raise ValueError('Object class changed for the same UUID')
    include_payloads = request.get('include_payloads', True)
    modules = _module_routes(new_meta or old_meta) if module_diffs else {}
    changes = []
    for name in sorted(set(old) | set(new)):
        left, right = old.get(name), new.get(name)
        if left == right:
            continue
        row = dict(name=name, **comparison_record(left, right, name, include_payloads=include_payloads))
        if name in modules:
            row['bsl'] = _bsl(modules[name], left, right)
        changes.append(row)
    if not include_payloads:
        for metadata in (old_meta, new_meta):
            if metadata is not None:
                del metadata['data'], metadata['externals']
    return dict(object_id=oid, action='create' if before is None else 'delete' if after is None else 'modify',
                before=old_meta, after=new_meta, streams=changes,
                content_changed=bool(changes), representation='native')


def read_object(repository, object_id):
    """Compare a complete native snapshot only after verifying its version."""
    from crs_tools.repository.repository_objects import public_description

    version = repository.session.version()
    description = repository.descriptions({object_id})[object_id]
    index = repository.read_snapshot(description, version, with_streams=True)
    repository.check_version(version)
    content = compare(dict(object_id=object_id, after=index))
    return dict(repository_version=version, description=public_description(description), native=content)
