"""Safe, environment-local evidence of the last completed synchronization."""
from datetime import datetime, timezone
import errno
from hashlib import sha256
import json
import re
from uuid import uuid4

from crs_tools.changes.preparation_journal import atomic
from crs_tools.exports.xml_inventory import BindingMismatch
from crs_tools.workspace import sync_progress, timing
from crs_tools.workspace.initial_export import InitialExportError
from crs_tools.runtime import operation_lock


# Only fixed explanations may cross the process boundary. In particular, paths,
# compiler output, payloads and server messages can all contain credentials.
_REASONS = (
    'Historical rows differ from verified form edits', 'Historical selection differs from native registration',
    'Foreign historical rows context', 'Foreign historical CF header', 'Unverified historical form stream',
    'Historical form differs from covered files', 'Unverified historical CF body or stream',
    'Repository changed during object read', 'Active XML baseline changed', 'Missing requested Git baseline',
    'Missing verified shared inventory', 'Missing frozen native index checksum',
    'Native cache does not match the selected repository revision',
    'Native record checksum mismatch', 'Missing shared native snapshot',
    'Shared native record checksum mismatch', 'Shared native snapshot checksum mismatch',
    'Shared native generation mismatch', 'Shared native database error',
    'Frozen baseline CF was modified', 'Frozen XML inventory changed',
    'Frozen module differs from its source CF', 'Cache changed while building XML delta',
    'Main configuration changed before export', 'Repository advanced during module export',
    'Unverified previous extension tree', 'Git XML operation failed',
    'Fragment exceeds read_context_bodies', 'Source revision changed during refresh',
    'Snapshot branch differs from expected_commit', 'Source changed during export',
    'Repository operation timed out', 'Repository authentication failed',
    'Insufficient disk space for the repository operation', 'Current baseline differs from Git',
    'Unsafe extension source directory', 'Snapshot branch changed before source refresh',
    'Missing verified Git snapshot', 'CFE sync requires a configured platform_tool or runtime.designer',
)


def failure(error, stage, code='workspace_conflict'):
    """Follow translations (including CLIError) without exposing exception text."""
    result = dict(code=getattr(error, 'code', code))
    seen = set()
    row = None
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        stage = getattr(error, 'sync_stage', stage)
        row = getattr(error, 'sync_component', row)
        if row and row.get('reason'):
            result['reason'] = row['reason']
        message = str(error)
        for reason in _REASONS:
            if message.startswith(reason):
                result['reason'] = reason
                break
        if isinstance(error, OSError) and error.errno is not None:
            result['errno'] = error.errno
            result.setdefault('reason', errno.errorcode.get(error.errno, type(error).__name__))
        trace = error.__traceback__
        while trace:
            frame = trace.tb_frame
            module = frame.f_globals.get('__name__', '')
            if module.startswith('crs_tools.'):
                result['origin'] = module + '.' + frame.f_code.co_name + ':' + str(trace.tb_lineno)
                # Only expose an exact fixed string from the raising CRS function.
                # Never echo interpolated values or arbitrary exception arguments.
                if (not trace.tb_next and type(error) is ValueError and 8 <= len(message) <= 180
                        and message in frame.f_code.co_consts):
                    result.setdefault('reason', message)
            trace = trace.tb_next
        result['exception'] = type(error).__name__
        if isinstance(error, BindingMismatch):
            result.pop('errno', None)
            result.update(error.details, reason=message, next_action='inspect_xml_bindings')
            break
        if isinstance(error, InitialExportError):
            result.update(reason=message, next_action='inspect_initial_export')
            break
        if isinstance(error, operation_lock.Busy):
            result.update(reason='Workspace is busy', next_action='wait_for_sync')
            break
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    result.setdefault('reason', result['exception'])
    result['stage'] = stage
    if result['exception'] == 'RepositoryAdvanced' or result['reason'] in (
            'Repository advanced during preview', 'Source changed during export'):
        result['next_action'] = 'refresh_preview'
    elif (result['reason'] in ('history_diverged', 'unsupported_historical_registration',
                              'Observed revision missing or replaced') or stage.startswith('history.')
          or stage == 'initial.catch_up' or result['exception'] == 'HistoryStateError'):
        result['next_action'] = 'check_history'
    elif result.get('errno') == errno.ENOENT:
        result.setdefault('next_action', 'check_missing_files')
    elif stage.startswith('xml.') or stage == 'baseline':
        result.setdefault('next_action', 'inspect_initial_export')
    elif stage.startswith('native.') or result['reason'].startswith('Missing '):
        result.setdefault('next_action', 'check_native_cache')
    if row and row.get('path'):
        result.update(component=row['path'], profile=row.get('profile'), number=row.get('number'),
                      previous_number=row.get('previous_number'))
    return result


def _path(config):
    key = sha256(config['environment'].encode()).hexdigest()
    return config['git_directory'] / ('crs-last-sync-' + key + '.json')


def last(config):
    path = _path(config)
    try:
        if path.is_symlink() or path.stat().st_size > 8192:
            raise ValueError
        data = json.loads(path.read_bytes())
        allowed = {'environment', 'operation_id', 'action', 'status', 'commit', 'finished_at',
                   'code', 'exception', 'errno', 'reason', 'origin', 'stage',
                   'component', 'profile', 'number', 'previous_number', 'next_action'}
        if isinstance(data, dict) and data.get('next_action') == 'inspect_xml_bindings':
            if not all(BindingMismatch.valid(data.get(key)) for key in BindingMismatch.fields):
                raise ValueError
            allowed.update(BindingMismatch.fields)
        if (not isinstance(data, dict) or data.get('environment') != config['environment']
                or data.get('next_action') not in (None, 'inspect_xml_bindings', 'inspect_initial_export',
                    'check_history', 'check_native_cache', 'check_missing_files', 'wait_for_sync', 'refresh_preview')
                or data.keys() - allowed or any(isinstance(v, (dict, list, float))
                                                for k,v in data.items() if k not in BindingMismatch.fields)
                or data.get('action') not in ('workspace.sync', 'workspace.init')
                or data.get('status') not in ('ready', 'failed')
                or not re.fullmatch('[a-f0-9]{32}', data.get('operation_id', ''))):
            raise ValueError
        return data
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, OSError, RecursionError):
        return dict(status='unavailable')


def writer_path(config):
    path = _path(config)
    return path.parent.parent / (path.parent.name + '.' + path.stem + '.lock')


def status(config):
    report = last(config)
    return dict(last_sync=report, **sync_progress.read(
        _path(config).with_suffix('.sqlite3'), config['components'], report))


def track(operation, config, params, *args, **kwargs):
    if params.get('dry_run', True) is not False:
        return operation(config, params, *args, **kwargs)
    if config.get('source_directory'):
        try:
            with operation_lock.writer(writer_path(config), 'Workspace is busy'):
                return _track(operation, config, params, *args, **kwargs)
        except operation_lock.Busy as exc:
            exc.diagnostic = failure(exc, 'lock')
            raise
    return _track(operation, config, params, *args, **kwargs)


def _track(operation, config, params, *args, **kwargs):
    report = dict(environment=config['environment'], operation_id=uuid4().hex,
                  action='workspace.init' if kwargs.get('init_request') else 'workspace.sync',
                  status='failed')
    monitor = sync_progress.Monitor(_path(config).with_suffix('.sqlite3'), report, config['components'])
    with monitor.track(), timing.history_routes() as routes:
        try:
            result = _apply(report, operation, config, params, *args, **kwargs)
        except Exception as exc:
            if routes:
                # The persistent last-sync record has a fixed scalar schema.
                exc.diagnostic = dict(report, history_projection=routes)
            raise
        if routes:
            result.get('sync', result)['history_projection'] = routes
        return result


def _apply(report, operation, config, params, *args, **kwargs):
    try:
        result = operation(config, params, *args, **kwargs)
        sync = result.get('sync', result)
        if sync.get('ready'):
            report['status'] = 'ready'
        if sync.get('commit'):
            report['commit'] = sync['commit']
        report.update(sync.get('diagnostic', {}))
        sync['diagnostic'] = report
        return result
    except Exception as exc:
        report.update(failure(exc, 'sync', 'local_error'))
        exc.diagnostic = report
        raise
    finally:
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        try:
            atomic(_path(config), report)
        except (OSError, ValueError, TypeError, KeyError):
            report['persisted'] = False
