"""Addressed reads for Git revisions. The RPC client version always names the live head."""
from hashlib import sha256
from contextlib import contextmanager

from crs_tools.build import extension_refresh
from crs_tools.cache import repository_cache, shared_native
from crs_tools.cache.shared_extension import ExtensionCache
from crs_tools.changes.native_history import History
from crs_tools.exports import partial_baseline
from crs_tools.formats import native_metadata as native
from crs_tools.repository import repository_metadata
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import native_revision
from crs_tools.workspace.native_revision import changes
from crs_tools.workspace import environment_snapshot as snapshot, git_baseline, partial_delta, repository_baseline


def check(repository, row, config):
    old = row['prior']
    previous = row['preceding']
    if (repository.repository_id() != row['repository_id'] or old['platform'] != config['platform']
            or old['endpoint'] != snapshot.snapshot_endpoint(config['url'])
            or any(previous[k] != old[k] for k in snapshot.BINDING)
            or any(row[k] != old[k] for k in ('kind', 'path', 'profile', 'repository_id'))
            or not old['number'] <= previous['number'] < row['number'] < row['head_number']
            or row['number'] != previous['number'] + 1):
        raise ValueError('Historical component differs from the verified plan')
    expected = row['series'].get('identities')
    if expected is not None:
        if (expected.get(row['head_number']) != row['head_version']
                or expected.get(row['number']) != row['repository_version']
                or previous['repository_version'] != (old['repository_version'] if previous['number'] == old['number']
                                                      else expected.get(previous['number']))):
            raise ValueError('Historical version differs from the verified plan')
    repository.check_version(row['head_version'])
    history = History(repository.session, repository.work)
    history.check_version_identities({row['number']: row['repository_version']},
                                     first=row['number'], last=row['number'])
    return history


def records(repository, rows, head, folder, streams=None):
    """Use the same checked descriptor/stream transport as the current native delta."""
    if not rows:
        return
    requests = [dict(object_id=oid, streams=[dict(name=k, version=v)
                 for k,v in (streams or {}).get(oid, {}).items()]) for oid in rows]
    fetched = repository.cache_snapshots(rows, head, requests, folder)
    if fetched.keys() != rows.keys():
        raise ValueError('Incomplete historical object delta')
    for oid, index in fetched.items():
        _, (_, meta, body, external) = index.entries[oid]
        docs = repository_metadata.documents(index.payloads[meta], oid)
        yield oid, docs, index.payloads[body], {k:index.payloads[v] for k,v in external.items()}


def extension_delta(repository, history, base, row, folder):
    """Use the old generation even on retry when SQLite has already advanced."""
    start, end = base['repository_number'], row['number']
    history.check_version_identities({start: base['repository_version']}, first=start, last=start)
    live, removed = native_revision.between(history, start, end, component='extension')
    docs = {k:d for k,d,_,_ in records(repository, live, row['head_version'], folder)}
    return docs, removed, dict(base_number=start, target_number=end, delta_descriptors=len(docs),
                               delta_metadata_bytes=sum(len(native.text_bytes(d)) for d in docs.values()))


@contextmanager
def extension(repository, history, row, config, folder, binding):
    if not config.get('shared_native_directory'):
        raise ValueError('Historical CFE delta requires a shared native cache')
    root = row['prior']['root_id']
    series = row['series']
    previous = row['preceding']
    cache = ExtensionCache(config, binding)
    if 'step' not in series and cache.missing():
        head = dict(cache.binding, repository_version=row['head_version'])
        number = row['head_number']
        if (repository_cache.repository_binding(repository) != head
                or any(head[k] != row['prior'][k] for k in ('platform','repository_id'))
                or binding['platform'] != config['platform'] or not row['number'] < number):
            raise ValueError('Extension head differs from the verified plan')
        history.check_version_identities({number: head['repository_version']}, first=number, last=number)
        repository.check_version(head['repository_version'])
        head['root_id'] = root
        current = extension_refresh.refresh(repository, None, None, expected=head, config=config, work=folder)
        if any(current[k] != v for k,v in head.items()):
            raise ValueError('Unexpected native extension head')
        repository.check_version(head['repository_version'])
    with cache.historical(series, root, previous['repository_version']) as (state, records):
        old = records.index()
        if 'step' in series:
            base = dict(previous, repository_number=previous['number'])
        else:
            base = dict(state)
            if base['repository_version'] == row['head_version']:
                if base.get('repository_number', row['head_number']) != row['head_number']:
                    raise ValueError('Cached CFE head differs from history')
                base['repository_number'] = row['head_number']
            if base['repository_version'] == row['repository_version']:
                if base.get('repository_number', row['number']) != row['number']:
                    raise ValueError('Cached CFE revision differs from history')
                yield None, old, None
                return
            if base['repository_version'] == row['prior']['repository_version']:
                if base.get('repository_number', row['prior']['number']) != row['prior']['number']:
                    raise ValueError('Cached CFE revision differs from Git')
                base['repository_number'] = row['prior']['number']
        if not base.get('repository_number') or base['repository_number'] > row['head_number']:
            raise ValueError('Unknown position of the cached extension in history')
        delta = extension_delta(repository, history, base, row, folder)
        verified = extension_refresh.merge_delta(repository, base, old, row['head_version'], folder, delta)
        yield old, records.current, verified


def _configuration_basis(row, config):
    cache = repository_cache.Cache(config['cache_directory'])
    pin = repository_baseline.header(cache.directory)
    state = cache.load_index(keyed=True)
    if pin.get('kind') == 'complete':
        path = cache.directory/'generations'/state['generation']/'base.cf'
        if config.get('shared_native_directory') and not path.exists() and not path.is_symlink():
            state = cache.load_index()
            cf = shared_native.SharedCache(cache.directory, config['shared_native_directory'])
        else:
            state, cf = cache.load_state()
    if (pin.get('kind') not in ('partial','complete') or 'git_xml' not in pin
            or row['prior']['coverage'] != pin['kind']
            or pin['repository_version'] != row['head_version'] or pin['cache_generation'] != state['generation']
            or any(pin[k] != row['prior'][k] for k in ('repository_id','platform','root_id'))
            or any(pin[k] != state[k] for k in ('repository_id','platform','root_id','repository_version','cf_sha256'))):
        raise ValueError('Historical CF delta requires a matching indexed Git baseline')
    pinned = git_baseline.Source(pin)
    source = git_baseline.Tree(git_baseline.Git(config['git_directory']), pinned.tree)
    if pin['kind'] == 'complete':
        files = repository_baseline.complete_inventory(cache.directory/'baselines'/pin['baseline_id'], pin)
        return source, dict(files=files, pin=pin), state, cf
    data = partial_baseline.verify(cache.directory/'baselines'/pin['baseline_id'],pin)
    if 'ConfigDumpInfo.xml' in data['files'] or snapshot.index_hash(data['files']) != pin['git_xml']['index_sha256']:
        raise ValueError('Cannot prove the historical CF inventory')
    store = (shared_native.SharedCache(cache.directory, config['shared_native_directory'])
             if config.get('shared_native_directory') else cache)
    return source, data, state, store


def _inventory(source, files, previous):
    """Rebuild the predecessor index from its Git diff, without rereading the entire CF."""
    before = git_baseline.Tree(source.git, previous['tree'])
    changed = source.changed(before.tree)
    if len(files) != previous['files'] or not changed <= files.keys():
        raise ValueError('Historical CF membership changed')
    result = dict(files)
    for name in changed:
        raw = before.blob(name)
        result[name] = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
    if snapshot.index_hash(result) != previous['index_sha256']:
        raise ValueError('Historical CF inventory differs from Git')
    return result


def configuration(repository, history, row, config, folder, args):
    series = row['series']
    if 'basis' not in series:
        series['basis'] = _configuration_basis(row, config)
    source, data, state, store = series['basis']
    previous = row['preceding']
    if 'pin' in data:
        if 'export_attempt' in row:
            pin = data['pin']
            row['export_attempt'].bind(config['cache_directory'], state, [
                pin['git_xml'], pin['kind'], pin['baseline_id'], config.get('shared_native_directory'),
                row['prior'], previous, row['number'], row['repository_version'], series['identities']])
        from crs_tools.workspace import complete_history
        if isinstance(store, shared_native.SharedCache) and 'native' not in data:
            data['native'] = series['resources'].enter_context(
                store.history_reader(state, checkpoints='identities' in series))
        return complete_history.project(repository, history, row, config, folder, args, records,
                                        source, data, state, store)
    stream = series['git_history']
    if source.git.directory != stream.git.directory:
        raise ValueError('Historical CF belongs to another Git repository')
    restored = series.pop('restored_inventory', None)
    if restored and restored[0] == previous['tree']:
        series['files'] = restored[1]
        if (len(series['files']) != previous['files']
                or snapshot.index_hash(series['files']) != previous['index_sha256']):
            raise ValueError('Historical CF inventory differs from Git')
    elif series.get('tree') != previous['tree']:
        series['files'] = _inventory(source, data['files'], previous)
    files = series['files']
    rows = changes(history, row['number'], row['number'])
    if any(r['deleted'] or r['own_version'] == 1 or oid not in state['objects'] for oid,r in rows.items()):
        raise ValueError('Historical CF delta requires stable object membership')
    step = native_revision.read(repository, row, folder, records, state, rows)
    updates = {}
    if step.packed.keys() & step.objects.keys():
        raise ValueError('Unverified historical CF body or registration')
    for oid, obj in step.objects.items():
        for key in (oid, *obj['externals']):
            if key in step.packed:
                continue
            for name in data['entries'][key]['outputs']:
                info = data['files'][name]
                if info['owner_ids'] != [oid]:
                    raise ValueError('Ambiguous historical XML ownership: ' + name)
                if info['sha256'] != files[name]['sha256']:
                    updates[name] = frozen_bytes(source, name, info)
    if step.packed:
        packed = store.selected(state, step.packed)
        if packed.keys() != step.packed.keys():
            raise ValueError('Missing verified module source')
        for key,value in step.packed.items():
            name,raw = partial_delta.module_file(data, key, native.inflate(packed[key]), native.inflate(value), source)
            if name in updates:
                raise ValueError('Overlapping historical XML outputs')
            updates[name] = raw
    if not updates.keys() <= files.keys():
        raise ValueError('Historical CF membership changed')
    projected = stream.project(previous['tree'], updates, files=files)
    series['tree'] = projected.tree
    files.update({p:dict(bytes=len(b),sha256=sha256(b).hexdigest()) for p,b in updates.items()})
    return git_baseline.component(**args, binding=dict(previous, repository_version=row['repository_version']),
                                  directory=projected, files=dict(files), coverage='partial'), {}
