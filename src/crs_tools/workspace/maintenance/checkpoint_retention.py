"""Hand verified sync checkpoints from Git to SQLite only after local publication."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

from crs_tools.cache import repository_cache, shared_native
from crs_tools.workspace.git_repository import Git

ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError)


def _prefix(environment, kind):
    return 'refs/crs-' + kind + '/' + sha256(environment.encode()).hexdigest() + '/'


def _validate(environment, claims):
    if not isinstance(claims, dict) or not claims:
        raise ValueError('invalid_checkpoint_batch')
    pattern = _prefix(environment, 'sync') + r'[0-9a-f]{64}-[0-9a-f]{32}'
    for ref, claim in claims.items():
        if not re.fullmatch(pattern, ref) or not re.fullmatch('[0-9a-f]{40}', claim['oid']):
            raise ValueError('invalid_checkpoint_identity')


def _points(batch):
    return {ref:dict(claim['native'], environment=batch['environment'], baseline=batch['baseline'])
            for ref, claim in batch['claims'].items() if 'native' in claim}


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':')).encode()


def _receipt(batch):
    return _prefix(batch['environment'], 'retire') + sha256(_encode(batch)).hexdigest()


def _refs(git, prefix):
    raw = git.execute('for-each-ref', '--format=%(refname) %(objectname)', prefix).stdout
    return dict(line.split() for line in raw.decode().splitlines())


def inspect(git, environment):
    return dict(environment=environment, references=len(_refs(git, _prefix(environment, 'sync'))),
                receipts=len(_refs(git, _prefix(environment, 'retire'))))


def _seal(git, head, environment, claims, batch=None):
    """Either all exact refs retire with a durable handoff, or none do."""
    _validate(environment, claims)
    if not re.fullmatch('[0-9a-f]{40}', head):
        raise ValueError('invalid_checkpoint_head')
    commands = [f'verify {git.source_ref} {head}']
    if batch:
        receipt = _receipt(batch)
        oid = git.execute('hash-object', '-w', '--stdin', input=_encode(batch)).stdout.decode().strip()
        if _refs(git, receipt).get(receipt) == oid:
            return
        commands.append(f'create {receipt} {oid}')
    commands.extend(f"delete {ref} {entry['oid']}" for ref,entry in claims.items())
    git.execute('update-ref','--no-deref','--stdin', input=('\n'.join(commands)+'\n').encode())


def git_only(git, head, environment, claims):
    try:
        if any('native' in entry for entry in claims.values()):
            raise ValueError('missing_history_basis')
        if claims:
            _seal(git, head, environment, claims)
        return dict(status='removed' if claims else 'unchanged', references=len(claims))
    except ERRORS:
        return dict(status='deferred', reason='checkpoint_refs_changed')


def _store(settings):
    store = shared_native.SharedCache(Path(settings['cache_directory']), settings['shared_native_directory'])
    if not store.path.is_file():
        raise ValueError('missing_history_database')
    return store


def _basis(environment, head, current, checksum):
    return dict(schema=1, environment=environment, commit=head, baseline=current['baseline_id'],
                generation=current['cache_generation'], checksum=checksum)


def pending(git, environment, head, current, checksum):
    """Never infer success from a missing export ref. Only accept Git's atomic receipt."""
    receipts = _refs(git, _prefix(environment, 'retire'))
    expected = _basis(environment, head, current, checksum)
    points, refs = {}, set()
    for ref, oid in receipts.items():
        batch = json.loads(git.execute('cat-file','blob',oid).stdout)
        if ref != _receipt(batch) or any(batch[k] != v for k,v in expected.items()):
            raise ValueError('checkpoint_basis_changed')
        claims = batch['claims']
        _validate(environment, claims)
        if refs.intersection(claims):
            raise ValueError('overlapping_checkpoint_attempts')
        refs.update(claims)
        points.update(_points(batch))
    return receipts, refs, points


@contextmanager
def _prepared(git, head, receipts, refs):
    # Hold the branch, absent source refs and exact receipts through SQLite commit.
    commands = ['start', f'verify {git.source_ref} {head}']
    commands.extend(f"verify {ref} {'0'*40}" for ref in sorted(refs))
    commands.extend(f'delete {ref} {oid}' for ref,oid in receipts.items())
    cmd, env = git.command('update-ref', '--no-deref', '--stdin')
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env) as proc:
        try:
            proc.stdin.write(('\n'.join(commands)+'\nprepare\n').encode())
            proc.stdin.flush()
            if [proc.stdout.readline().strip() for _ in range(2)] != [b'start: ok', b'prepare: ok']:
                raise ValueError('checkpoint_refs_changed')
            yield
            proc.stdin.write(b'commit\n')
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise ValueError('checkpoint_receipt_pending')
        finally:
            if proc.poll() is None:
                # Let Git release ref locks on rollback, including a failed
                # SQLite commit. Closing the pipe aborts a prepared transaction.
                try:
                    if not proc.stdin.closed:
                        proc.stdin.close()
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()


def collect(settings, git, head, current, plan, *, dry_run=False, expected=None):
    receipts, refs, points = plan
    report = dict(receipts=len(receipts), points=0, blobs=0, logical_bytes=0)
    if not receipts:
        return report
    def release(apply):
        if points:
            store = _store(settings)
            with shared_native.database(store.path, write=apply) as db:
                report.update(shared_native.release_history(db, store.env, current['cache_generation'],
                                                            points, apply=apply, replay=True))
                if expected is not None and report != expected:
                    raise ValueError('cleanup_plan_changed')
    if dry_run:
        prefix = next(iter(refs)).rsplit('/', 1)[0] + '/'
        if git.head() != head or refs.intersection(_refs(git, prefix)):
            raise ValueError('checkpoint_refs_changed')
        release(False)
    else:
        with _prepared(git, head, receipts, refs):
            release(True)
    return report


def complete(config, settings, result, baseline, finish):
    """Called under the environment writer lock, after src, optional RLM, HEAD and pin_git."""
    claims = config['checkpoint_claims']
    head = result['commit']
    environment = config['environment']
    try:
        git = Git(config['git_directory'], result['branch'])
        if not baseline or not baseline.get('git_xml'):
            return git_only(git, head, environment, claims)
        cache = repository_cache.Cache(Path(settings['cache_directory']))
        with cache.locked():
            from crs_tools.cache import baseline_state
            current = baseline_state.header(cache.directory)
            generation = baseline['cache_generation']
            checksum = cache.index_checksum(generation)
            if (not checksum or current['baseline_id'] != baseline['baseline_id']
                    or current['cache_generation'] != generation or current['git_xml']['commit'] != head
                    or git.head() != head):
                raise ValueError('checkpoint_basis_changed')
            if claims:
                batch = dict(_basis(environment, head, current, checksum), claims=claims)
                points = _points(batch)
                if points:
                    store = _store(settings)
                    with shared_native.database(store.path) as db:
                        shared_native.release_history(db, store.env, generation, points)
                _seal(git, head, environment, claims, batch)
            finish(config, head)
            plan = pending(git, environment, head, current, checksum)
            counts = collect(settings, git, head, current, plan)
            return dict(status='removed' if plan[0] else 'unchanged', references=len(claims), **counts)
    except ERRORS:
        return dict(status='deferred', reason='checkpoint_cleanup_pending')
