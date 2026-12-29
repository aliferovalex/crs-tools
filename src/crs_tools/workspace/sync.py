"""Preview and publish a registered environment using read-only depot access."""
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from crs_tools.workspace.timing import stage as timed

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import environment_resume, initial_export, publication_recovery, revision_history, sync_report, timing
from crs_tools.workspace.git_repository import Git
from crs_tools.workspace.history_git import HistoryGit
from crs_tools.workspace.maintenance import checkpoint_retention
from crs_tools.repository.repository_objects import RepositoryAdvanced
from crs_tools.workspace import environment as agent_environment


def read_head(session, folder, prior, *, include_revisions=False, include_authors=True):
    """Use only depot information, current version and (when needed) version headers."""
    from crs_tools.changes.native_history import History, HistoryStateError, version_identities, remember_versions
    history = History(session, folder)
    revisions = []
    from crs_tools.repository.repository_user_rpc import scoped_authors
    component = None
    if include_revisions and include_authors and scoped_authors(session):
        component = history.repository.depot_identifiers()
        repository = component[0]
    else:
        repository = history.repository.repository_id()
    version = session.version()
    snapshot.snapshot_id(repository)
    snapshot.snapshot_id(version)
    same = prior and prior['repository_id'] == repository
    ids = None
    if same and prior['repository_version'] == version:
        number = prior['number']
    else:
        versions = history.versions(include_file=False, since=prior['number'] if same else None)
        number = max((v['number'] for v in versions), default=0)
        ids = version_identities(versions, last=number)
        if ids.get(number) != version or list(ids.values()).count(version) != 1:
            raise HistoryStateError('Inconsistent repository head')
        if same:
            if ids.get(prior['number']) != prior['repository_version']:
                raise HistoryStateError('Snapshot revision missing or replaced', 'history_diverged')
            witness = prior.get('observed_head')
            if witness and ids.get(witness[0]) != witness[1]:
                raise HistoryStateError('Observed revision missing or replaced', 'history_diverged')
            if prior.get('verify_ancestor') and (
                    sum(prior['number'] <= n <= number for n in ids) != number - prior['number'] + 1
                    or len(set(ids.values())) != len(ids)):
                raise HistoryStateError('Incomplete history during initialization', 'history_diverged')
            if include_revisions and number > prior['number'] and prior.get('coverage') != 'selected-objects-only':
                revisions = revision_history.read(session, versions, ids, prior['number'], number,
                                                  include_authors=include_authors, component=component)
    unsupported = None
    if len(revisions) > 1 and prior.get('kind') == 'cf':
        seen, erased = {}, set()
        for step in revisions:
            for item in history.objects(step['number']):
                oid = item['id']
                if item['deleted'] or item['own_version'] == 1:
                    step['cf_membership'] = True
                # Tombstones need not carry the former class and parent.
                if item['deleted']:
                    if oid == prior.get('root_id') or oid in erased:
                        unsupported = 'unsupported_historical_registration'
                        break
                    erased.add(oid)
                    continue
                identity = (item.get('class_id'), item.get('parent_id'))
                if oid in erased or seen.setdefault(oid, identity) != identity:
                    unsupported = 'unsupported_historical_registration'
                    break
            if unsupported:
                break
    if session.version() != version:
        raise HistoryStateError('Repository advanced during preview')
    if ids is not None:
        remember_versions(repository, session.platform, version, ids)
    result = dict(repository_id=repository, repository_version=version, number=number)
    if same and prior.get('verify_ancestor') and number > prior['number']:
        result['verified_ancestor'] = prior['repository_version']
    if unsupported:
        result['history_block'] = unsupported
    if revisions:
        result['revisions'] = revisions
    return result


def preview(config, probe, error_type):
    environment = config['environment']
    git, head, previous = agent_environment.local_snapshot(config)
    components = config['components']
    rows = []
    for path in sorted(components.keys() | previous.keys()):
        profile = components.get(path)
        old = previous.get(path)
        row = dict(path=path, profile=profile, action='blocked',
                   kind='cf' if path == 'src/cf' else 'cfe',
                   previous_number=old['number'] if old else None,
                   previous_coverage=old['coverage'] if old else None)
        rows.append(row)
        if profile is None:
            row['reason'] = 'unresolved_source' if path in components else 'unregistered_component'
            continue
        try:
            with timed('heads.read', row):
                row.update(probe(profile, old))
        except error_type as error:
            row['reason'] = error.code
            continue
        row['action'] = agent_environment.component_action(row, old, config['document']['repositories'][profile])
        reason = row.pop('history_block', None)
        if reason and row['action'] == 'refresh':
            row.update(action='blocked', reason=reason)
    identities = Counter(row['repository_id'] for row in rows if 'repository_id' in row)
    for row in rows:
        if identities[row.get('repository_id')] > 1:
            row.update(action='blocked', reason='duplicate_repository')
    if git.head() != head:
        raise ValueError('Snapshot branch changed during preview')
    counts = Counter(row['action'] for row in rows)
    return dict(environment=environment, branch=git.source_branch, commit=head, dry_run=True,
                ready=not counts['blocked'], counts=dict(counts), components=rows)


def synchronize(config, params, probe, export, error_type, *, prepare_main=None):
    with timed('preview'):
        plan = checked_plan(config, params, probe, error_type)
    plan['commit_mode'] = revision_history.mode(config, params)
    if plan['commit_mode'] not in revision_history.MODES:
        raise error_type('invalid_request', 'Invalid commit_mode')
    if params.get('dry_run', True) is not False:
        for row in plan['components']:
            row.pop('revisions', None)
            if row['action'] == 'refresh':
                row['new_revisions'] = row['number'] - row['previous_number']
        return plan
    if not plan['commit'] and prepare_main and config.get('initial_cache'):
        return _initial(config, plan, probe, export, error_type, prepare_main)
    identities = {r['path']: [(i['number'], i['repository_version']) for i in r.get('revisions', ())]
                  for r in plan['components']}
    try:
        return _publish(config, plan, probe, export, error_type, prepare_main)
    except ValueError as exc:
        # CLI translations keep the original cause. Never retry unrelated failures.
        if not plan['commit'] or not _advanced(exc):
            raise
        with timed('preview.retry'):
            retry = checked_plan(config, dict(params, expected_commit=plan['commit']), probe, error_type)
            retry['commit_mode'] = plan['commit_mode']
            if not _successor(plan, retry, identities):
                raise
        result = _publish(config, retry, probe, export, error_type, prepare_main)
        result['replanned'] = True
        return result


def _initial(config, plan, probe, export, error_type, prepare_main):
    """Freeze each component once and limit catch-up to one normal delta plan."""
    marker = initial_export.version_set(config, plan, probe)
    observed = {}
    config = dict(config, observed_heads=observed, staged_extensions={})
    git = Git(config['git_directory'], plan['branch'])
    exports = environment_resume.Exports(git, config, None)
    timing.plan(plan['components'], plan['commit_mode'])
    with timed('initial.extensions'):
        for row in plan['components']:
            if row['kind'] != 'cfe':
                continue
            with timed('component', row):
                source = exports.restore(row)
                restored = source is not None
                if not restored:
                    source = _export_component(config, exports, row, None, export, error_type)
                config['staged_extensions'][row['path']] = source, restored
                timing.prepared(row, restored=restored)
    config['initial_claims'] = exports.claims
    first = _publish(config, plan, probe, export, error_type, prepare_main)
    config.pop('initial_claims')
    marker.unlink()
    if not first.get('behind'):
        return first
    with timed('initial.catch_up'):
        from crs_tools.workspace import baseline_publication, repository_baseline
        cache = Path(config['initial_cache'])

        def bind(commit):
            if (cache/'baseline.json').is_file():
                main = snapshot.read_snapshot(git, commit, plan['environment'])['src/cf']
                baseline_publication.pin_git(cache, repository_baseline.header(cache), git,
                                             plan['environment'], commit, main)

        bind(first['commit'])

        def verify_seen(name, prior):
            witness = observed.get(name)
            return probe(name, dict(prior, observed_head=witness) if witness and prior else prior)

        next_plan = checked_plan(config, dict(expected_commit=first['commit'], dry_run=False), verify_seen, error_type)
        next_plan['commit_mode'] = plan['commit_mode']
        for row in next_plan['components']:
            previous = first['behind'].get(row['path'])
            if previous and (row['number'] < previous or
                             row['number'] == previous and row['repository_version'] != observed[row['profile']][1]):
                raise error_type('workspace_conflict', 'Observed revision missing or replaced')
        result = _publish(config, next_plan, probe, export, error_type, prepare_main)
        if result.get('behind'):
            bind(result['commit'])
        result['commits'] = first['commits'] + result['commits']
        result.update(previous_commit=None, initial_commit=first['commit'], changed=True)
        return result


def _advanced(exc):
    seen = set()
    while exc and id(exc) not in seen:
        if isinstance(exc, RepositoryAdvanced):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return False


def _successor(plan, retry, identities):
    before = {item['path']:item for item in plan['components']}
    after = {item['path']:item for item in retry['components']}
    if plan['commit'] != retry['commit'] or before.keys() != after.keys():
        return False
    advanced = False
    for path, old in before.items():
        new = after[path]
        if (old['repository_id'] != new['repository_id'] or old['profile'] != new['profile']
                or new['number'] < old['number']):
            return False
        prefix = identities[path]
        incoming = [(i['number'],i['repository_version']) for i in new.get('revisions', ())]
        if incoming[:len(prefix)] != prefix:
            return False
        if new['number'] == old['number']:
            if new['repository_version'] != old['repository_version']:
                return False
            continue
        if old['action'] != 'reuse' and not any(
                r['number'] == old['number'] and r['repository_version'] == old['repository_version']
                for r in new.get('revisions', ())):
            return False
        advanced = True
    return advanced


def _publish(config, plan, probe, export, error_type, prepare_main):
    try:
        with timed('history.order'):
            revisions = revision_history.ordered(plan)
    except ValueError as exc:
        raise error_type('workspace_conflict', str(exc)) from exc
    if plan['commit'] or 'staged_extensions' not in config:
        timing.plan(plan['components'], plan['commit_mode'])
    if prepare_main:
        if (config.get('complete_requested') and plan['components'][0].get('previous_coverage') == 'partial'
                and any(r['action'] != 'reuse' for r in plan['components'])):
            raise error_type('workspace_conflict', 'Synchronize pending revisions before completing the Git baseline')
        with timed('baseline', plan['components'][0]):
            config = dict(config, required_baseline=prepare_main(plan['components'][0]))
    with timed('git.publish'):
        return publish_plan(config, plan, probe, export, error_type, revisions=revisions)


def checked_plan(config, params, probe, error_type):
    plan = preview(config, probe, error_type)
    if params.get('dry_run', True) is not False:
        return plan
    expected = plan['commit']
    if 'expected_commit' in params and params['expected_commit'] != expected:
        raise error_type('workspace_conflict', 'Snapshot branch differs from expected_commit')
    if not plan['ready']:
        blocked = ', '.join(r['path'] + ' (' + r['reason'] + ')' for r in plan['components']
                            if r['action'] == 'blocked')
        first = next(r for r in plan['components'] if r['action'] == 'blocked')
        with timed('heads.read', first):
            raise error_type('workspace_conflict', 'Synchronization blocked: ' + blocked)
    return plan


def _export_component(config, exports, row, old, export, error_type):
    path = row['path']
    target = dict(row, prior=old) if old else row
    from crs_tools.exports import export_checkpoint
    try:
        with TemporaryDirectory(prefix='crs-sync-') as temp, export_checkpoint.attempt() as batch:
            if row.get('historical') and row['kind'] == 'cf':
                target['export_attempt'] = batch
            with timed('export.' + path):
                source, proof = export(target, Path(temp))
            stage = snapshot.import_tree
            if path == 'src/cf' and config.get('source_directory'):
                from crs_tools.workspace import environment_sources
                stage = environment_sources.delta_stage(old, source)
            with timed('git.import.' + path):
                base = old
                if row.get('historical') and isinstance(source[1], snapshot.TreeDelta):
                    if source[1].base == row['preceding']['tree']:
                        base = row['preceding']
                result = exports.save(row, source, proof, base, stage)
                batch.finish()
                return result, proof
    except error_type as exc:
        raise error_type(exc.code, path + ': ' + str(exc)) from exc
    except ValueError as exc:
        raise error_type('workspace_conflict', path + ': ' + str(exc)) from exc


def publish_plan(config, plan, probe, export, error_type, *, revisions=()):
    expected = plan['commit']
    pin = config.get('required_baseline')
    if pin and any(plan['components'][0][k] != pin[k] for k in ('repository_id', 'repository_version')):
        raise error_type('workspace_conflict', 'Main configuration advanced after initialization')
    git = Git(config['git_directory'], plan['branch'])
    old = snapshot.read_snapshot(git, expected, plan['environment'])
    exports = environment_resume.Exports(git, config, expected)
    sources = []
    resumed = []
    behind = {}

    def recheck():
        for row in plan['components']:
            with timed('heads.recheck', row):
                follow = 'observed_heads' in config
                live = probe(row['profile'], dict(row, verify_ancestor=True) if follow else row)
                if any(row[key] != live[key] for key in ('repository_id', 'repository_version', 'number')):
                    if follow and initial_export.successor(row, live):
                        behind[row['path']] = live['number']
                        config['observed_heads'][row['profile']] = live['number'], live['repository_version']
                        continue
                    raise error_type('workspace_conflict', 'Source changed during export: ' + row['path']) from RepositoryAdvanced()

    def staged(row):
        path = row['path']
        if not expected and path in config.get('staged_extensions', {}):
            source, restored = config['staged_extensions'].pop(path)
            if restored:
                resumed.append(path)
            return source
        with timed('git.restore', row):
            saved = exports.restore(row)
        if saved is not None:
            resumed.append(path + ('#' + str(row['number']) if row.get('historical') else ''))
            timing.prepared(row, restored=True)
            return saved
        with timed('component', row):
            result = _export_component(config, exports, row, old.get(path), export, error_type)
        timing.prepared(row, restored=False)
        return result

    targets = {row['path']: row for row in plan['components']}
    previous = dict(old)
    completion = None
    if (pin and pin.get('kind') == 'complete' and old.get('src/cf', {}).get('coverage') == 'partial'
            and old['src/cf']['repository_version'] == pin['repository_version']):
        completion = pin['git_xml']
        if (revisions or any(row['action'] != 'reuse' for row in plan['components'])
                or completion.get('origin_commit') != expected or completion.get('commit') is not None):
            raise error_type('workspace_conflict', 'Completion requires its unchanged partial parent')
    series = {}
    for path, entry in revisions:
        context = series.setdefault(path, dict(identities={}))
        context['identities'][entry['number']] = entry['repository_version']
        if entry.get('cf_membership'):
            context['membership'] = True
    steps = []
    closing_cf = None
    with TemporaryDirectory(prefix='crs-revisions-') as directory, HistoryGit(git) as stream, ExitStack() as resources:
        for path, entry in revisions:
            head = targets[path]
            component = None
            # A staged final basis proves the net change, not the last receipt.
            closing = (head['kind'] == 'cf' and entry['number'] == head['number']
                       and (series[path].get('structural') or entry.get('cf_membership')))
            if entry['number'] != head['number'] or closing:
                context = series[path]
                context.update(work=Path(directory))
                if head['kind'] == 'cf':
                    context.update(git_history=stream, resources=resources)
                historical = dict(head, historical=True, number=entry['number'],
                                  repository_version=entry['repository_version'],
                                  head_version=head['repository_version'], head_number=head['number'],
                                  preceding=previous[path], series=context)
                if closing:
                    historical['verify_final'] = True
                    context['structural'] = True
                result, proof = staged(historical)
                meta, tree, files = result
                if entry.get('cf_membership') and not (proof or {}).get('membership_sha256'):
                    raise error_type('workspace_conflict', 'Missing CF membership proof at revision '
                                     + str(entry['number']))
                if closing:
                    closing_cf = result, proof
                else:
                    component = dict(meta, tree=tree.oid)
                    previous[path] = component
                    if head['kind'] == 'cf' and proof and 'membership_sha256' in proof:
                        entry = dict(entry, membership_sha256=proof['membership_sha256'])
                        if proof.get('mode') in ('cf_rename', 'cf_structure'):
                            context['structural'] = True
                del result, files
            steps.append((path, entry, component))

    series.clear()
    for row in plan['components']:
        path = row['path']
        if completion and path == 'src/cf':
            from crs_tools.workspace.git_baseline import Source
            tree = Source(pin)
            files = tree.inventory()
            if len(files) != pin['file_count'] or snapshot.index_hash(files) != completion['index_sha256']:
                raise ValueError('Staged complete XML differs from Git')
            meta = dict(old[path], coverage='complete', files=len(files), index_sha256=completion['index_sha256'])
            meta.pop('tree')
            source = (meta, snapshot.StagedTree(tree.tree), files)
        elif row['action'] == 'reuse':
            reused = dict(old[path])
            reused.pop('tree')
            source = (reused, None, None)
        else:
            target = row
            if row['kind'] == 'cfe' and previous.get(path) != old.get(path):
                target = dict(row, preceding=previous[path])
            source, proof = closing_cf if path == 'src/cf' and closing_cf else staged(target)
            if (path == 'src/cf' and pin and not closing_cf and pin.get('git_xml', {}).get('removal_sha256')
                    and any(key == path for key, _, _ in steps)
                    and not any('membership_sha256' in item for key, item, _ in steps if key == path)):
                proof = dict(proof or {}, membership_sha256=snapshot.staged_membership(
                    git, old[path], previous[path], source, pin['git_xml']['removal_sha256']))
            if proof:
                if row['kind'] == 'cf' and 'membership_sha256' in proof:
                    steps = [(key, dict(item, membership_sha256=proof['membership_sha256'])
                              if key == path and component is None else item, component)
                             for key, item, component in steps]
                row['verification'] = proof
        meta = source[0]
        row.update(files=meta['files'], coverage=meta['coverage'])
        sources.append(source)
    evidence = (pin or {}).get('git_xml', {}).get('removal_sha256')
    claims = {**config.get('initial_claims', {}), **exports.claims}
    commits = []
    options = dict(completion=completion) if completion else {}
    if config.get('initial_cache') and pin and pin.get('git_xml'):
        def checkpoint(commit):
            if not behind:
                intent = dict(config, checkpoint_claims={**config.get('checkpoint_claims', {}), **claims})
                publication_recovery.record(intent, pin, expected, commit, plan['commit_mode'])
        options['before_update'] = checkpoint
    commit = snapshot.publish(git, plan['environment'], sources, expected=expected, recheck=recheck,
                              removal_sha256=evidence, steps=steps, commits=commits,
                              **options)
    if 'checkpoint_claims' in config:
        config['checkpoint_claims'].update(claims)
    elif not behind and claims:
        plan['checkpoint_cleanup'] = checkpoint_retention.git_only(git, commit, plan['environment'], claims)
    if behind:
        plan.update(ready=False, status='behind', behind=behind, failed_stage='heads.recheck',
                    diagnostic=dict(stage='heads.recheck', reason='Repository advanced during initialization',
                                    next_action='refresh_preview'))
    return dict(plan, dry_run=False, previous_commit=expected, commit=commit, changed=expected != commit,
                resumed_components=resumed, commits=commits)


def finish_workspace(config, result, baseline_id, ready):
    # The per-run RLM proofs have no consumers beyond source publication.
    config.pop('role_projections', None)
    deferred = dict(status='deferred', reason='workspace_not_ready', removed=0)
    if config.get('auto_remove_previous_cf'):
        from crs_tools.cache import cf_retention
        result['cf_cleanup'] = cf_retention.finish(config, baseline_id) if ready else deferred.copy()
        result['cf_cleanup'].setdefault('bytes_removed', 0)
    if config.get('xml_compact_interval'):
        from crs_tools.workspace import xml_retention
        result['xml_cleanup'] = xml_retention.finish(config, baseline_id) if ready else deferred
    if config.get('shared_native_directory') and config.get('environment_sync', {}).get('source_directory'):
        from crs_tools.cache import cf_retention
        from crs_tools.workspace.maintenance import generation_retention
        if ready:
            commit = result.get('sync', result).get('commit')
            cleanup = cf_retention.finish_temporary(config, baseline_id, commit)
            if cleanup:
                result['temporary_cf_cleanup'] = cleanup
                if cleanup['removed'] and 'cache_generation' in result:
                    result.pop('base_cf', None)
                    result['cf_storage'] = 'shared'
        completed = ready and all(result.get(key, {}).get('status') != 'deferred'
                                  for key in ('cf_cleanup', 'xml_cleanup', 'temporary_cf_cleanup'))
        result['generation_cleanup'] = (generation_retention.finish(config, baseline_id) if completed
                                        else dict(deferred, bytes_removed=0, released_snapshots=0))


def _sync_baseline(main, target, initialize):
    """Direct sync can reuse a matching active generation without reading the CF."""
    from crs_tools.workspace import repository_baseline
    from crs_tools.cache import repository_cache
    from crs_tools.cache import shared_native
    cache = Path(main['cache_directory'])
    if not (cache / 'baseline.json').is_file():
        return initialize(dict(allow_partial=not main.get('cf_exporter')))
    prior = repository_baseline.header(cache)
    if prior.get('working_directory'):
        raise repository_baseline.WorkspaceBindingError('Migrate the editable workspace with workspace.init before synchronization')
    if (target['action'] == 'reuse' and prior['platform'] == main['platform']
            and all(prior[k] == target[k] for k in ('repository_id', 'repository_version'))):
        generation = prior['cache_generation']
        if (repository_cache.Cache(cache).index_checksum(generation)
                and shared_native.available(cache, generation, main.get('shared_native_directory'))):
            return prior
    options = dict(allow_partial=prior.get('kind') == 'partial')
    return initialize(options)


def run(config, params, resolve, dispatch, error_type, *, main=None, init_request=None):
    """One checked plan, from component heads through projection and retention."""
    from crs_tools.changes.native_history import version_scope
    from crs_tools.workspace import environment_sources
    from crs_tools.workspace import repository_baseline
    from crs_tools.runtime import resource_limits

    managed = bool(config.get('source_directory')) and params.get('dry_run', True) is False
    profile = config['components']['src/cf']

    def invoke(name, **args):
        target = args.get('target')
        if target and target['kind'] == 'cf':
            settings = dict(main or resolve(name, 'workspace.init'), shared_sources=managed,
                            git_directory=config['git_directory'])
        else:
            settings = resolve(name, 'connect')
            if target:
                settings = dict(settings, git_directory=config['git_directory'])
                from crs_tools.cache.shared_extension import settings as extension_settings
                extension_settings(config, name, settings)
                settings.setdefault('compiler_timeout_seconds', 420)
        with resource_limits.scope(settings['limits']):
            return dispatch(dict(action='workspace.sync', profile=name, params=args), settings)

    def probe(name, prior):
        mode = revision_history.mode(config, params)
        result = invoke(name, prior=prior, include_revisions=bool(prior and 'tree' in prior and mode == 'per_revision'),
                        include_authors=params.get('dry_run', True) is False)
        if (len(result.get('revisions', ())) > 1 and prior and prior['kind'] == 'cf'
                and prior['coverage'] == 'complete' and 'history_block' not in result):
            from crs_tools.workspace import complete_history
            reason = complete_history.preflight(config['git_directory'], prior, main or resolve(name, 'workspace.init'))
            if reason:
                result['history_block'] = reason
        return result

    def export(row, folder):
        if (baseline and row['kind'] == 'cf' and row['action'] == 'initialize'
                and baseline.get('git_xml')):
            from crs_tools.workspace import environment_export
            return environment_export.frozen_component(main, row, baseline)
        return invoke(row['profile'], target=row, folder=folder)

    def prepare_main(target):
        nonlocal baseline, stage
        stage = 'baseline'

        def initialize(options):
            request = init_request or dict(action='workspace.init', profile=profile, params=options)
            with resource_limits.scope(main['limits']):
                try:
                    return dispatch(request, dict(main, expected_workspace_head=target))
                except error_type as exc:
                    if exc.code != 'workspace_delta_unsupported' or target.get('previous_number') is None:
                        raise
                    raise error_type(exc.code, f"{profile} #{target['previous_number']} -> "
                                     f"#{target['number']}: {exc}") from exc

        baseline = initialize(init_request['params']) if init_request else _sync_baseline(main, target, initialize)
        stage = 'git'
        return baseline

    baseline = None
    stage = 'preview'
    try:
        if managed:
            with timed('settings'):
                main = dict(main or resolve(profile, 'workspace.init'), role_projections={})
                environment_sources.validate(config, main)
        linked = managed and main.get('environment_sync', {}).get('environment') == config['environment']
        if managed and main.get('cache_directory'):
            config = dict(config, initial_cache=main['cache_directory'], checkpoint_claims={})
        from crs_tools.workspace.git_baseline import inventory_scope
        with version_scope(), inventory_scope():
            if init_request and init_request['params'].get('allow_partial') is False:
                config = dict(config, complete_requested=True)
            recovered = None
            if managed and config.get('initial_cache'):
                with resource_limits.scope(main['limits']):
                    recovered = publication_recovery.recover(config, params, main, error_type)
            if recovered:
                result, baseline, checksum = recovered
                config = dict(config, recovery_checksum=checksum)
            else:
                result = synchronize(config, params, probe, export, error_type,
                                     prepare_main=prepare_main if init_request is not None or linked else None)
    except repository_baseline.WorkspaceBindingError as exc:
        raise error_type('workspace_conflict', str(exc)) from exc
    except (ValueError, KeyError, TypeError, OSError) as exc:
        error = exc if isinstance(exc, error_type) else error_type(
            'workspace_conflict', 'Cannot verify the workspace at stage ' + stage)
        if baseline is None or init_request is None:
            if error is exc:
                raise
            raise error from exc
        result = dict(status='failed', ready=False, code=error.code, error=str(error), failed_stage=stage)
        result['diagnostic'] = sync_report.failure(exc, stage, error.code)

    if managed and result['ready']:
        try:
            tracked = baseline and baseline.get('git_xml') and config.get('initial_cache')
            if tracked and not result.get('local_recovery') and not result['changed']:
                publication_recovery.record(config, baseline, result['commit'], result['commit'], result['commit_mode'])
            pinned = dict(config, required_baseline=baseline) if baseline else config
            with timed('sources', result['components'][0]):
                result['sources'] = environment_sources.refresh(pinned, main, result)
                if 'checkpoint_claims' in config:
                    result['checkpoint_cleanup'] = checkpoint_retention.complete(
                        config, main, result, baseline, publication_recovery.finish)
            result['status'] = 'ready'
        except (ValueError, KeyError, TypeError, OSError) as exc:
            failed = 'rlm' if result.get('rlm', {}).get('status') == 'failed' else 'sources'
            result.update(status='failed', ready=False, failed_stage=failed,
                          error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__,
                          diagnostic=sync_report.failure(exc, failed))
            if failed == 'rlm':
                result['diagnostic']['stage'] = 'rlm'
                for key in ('component', 'profile', 'number', 'previous_number'):
                    result['diagnostic'].pop(key, None)

    if managed and not result['ready']:
        result['checkpoint_cleanup'] = dict(status='deferred', reason='workspace_not_ready')
    if config.get('diagnostics') and result.get('changed') is not None and not result.get('dry_run'):
        from crs_tools.workspace import diagnostic_history
        with timed('diagnostics'):
            result['diagnostics'] = diagnostic_history.run(config, {}, sync=result)

    if init_request is not None:
        baseline['sync'] = result
        return finish_initialization(main, baseline)
    if managed:
        finish_workspace(main, result, result.get('sources', {}).get('baseline_id'), result['ready'])
    return result


def finish_initialization(main, baseline):
    sync = baseline.get('sync', {})
    ready = sync.get('ready', True)
    if main.get('rlm'):
        if 'rlm' in sync:
            baseline['rlm'] = sync['rlm']
        elif ready:
            from crs_tools.workspace import rlm_workspace
            baseline['rlm'] = rlm_workspace.refresh(main, baseline)
        else:
            baseline['rlm'] = dict(status='skipped', reason='environment_sync_failed')
        ready = ready and baseline['rlm']['status'] == 'ready'
    with timed('cleanup'):
        finish_workspace(main, baseline, baseline.get('baseline_id'), ready)
    return baseline
